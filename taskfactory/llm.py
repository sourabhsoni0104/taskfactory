"""Minimal OpenAI-compatible chat client for free-tier providers (OpenRouter, Groq, Mistral).

Design points
-------------
* stdlib only (urllib): the factory has no SDK dependency.
* Every call is keyed by (model, messages, params) and cached on disk. A rerun
  replays cached answers, which makes runs repeatable and resumable across days
  of free-tier quota, and lets a run be replayed without any API key.
* Per role (ideate/spec/code/tests/repair/audit) each provider has a model
  fallback chain. A model that reports its daily quota exhausted is skipped for
  the rest of the run; a 429 per-minute limit waits and retries.
* A rolling 60-second token window per model keeps requests under free-tier
  tokens-per-minute limits; prompts are sized by the caller via char_budget().
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any

from .config import ROOT, Config
from .log import log


class LLMError(RuntimeError):
    pass


class RequestTooLarge(LLMError):
    pass


class Truncated(LLMError):
    """The model hit its completion limit, so the answer is empty (hidden reasoning) or cut off part-way."""


@dataclass
class Usage:
    calls: int = 0
    cached: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    by_model: dict[str, dict[str, int]] = field(default_factory=dict)
    by_role: dict[str, int] = field(default_factory=dict)

    def add(self, model: str, role: str, usage: dict[str, Any], cached: bool) -> None:
        self.calls += 1
        self.cached += int(cached)
        pt = int(usage.get("prompt_tokens") or 0)
        ct = int(usage.get("completion_tokens") or 0)
        self.prompt_tokens += pt
        self.completion_tokens += ct
        m = self.by_model.setdefault(model, {"calls": 0, "cached": 0, "prompt_tokens": 0, "completion_tokens": 0})
        m["calls"] += 1
        m["cached"] += int(cached)
        m["prompt_tokens"] += pt
        m["completion_tokens"] += ct
        self.by_role[role] = self.by_role.get(role, 0) + 1

    def as_dict(self) -> dict[str, Any]:
        return {"calls": self.calls, "cached": self.cached, "prompt_tokens": self.prompt_tokens,
                "completion_tokens": self.completion_tokens, "by_model": self.by_model, "by_role": self.by_role}


_ACCOUNT_ID = re.compile(r"\b(?:org|user|proj)[_-][A-Za-z0-9]{8,}\b")


def redact(text: str) -> str:
    """Providers echo account ids in error bodies; those errors end up in logs and evidence files."""
    return _ACCOUNT_ID.sub("<account>", text)


_THINK = re.compile(r"<think>.*?</think>\s*", re.S)


class LLM:
    def __init__(self, cfg: Config, offline: bool = False, providers: list[str] | None = None):
        self.cfg = cfg
        self.offline = offline or os.environ.get("TF_OFFLINE") == "1"
        llm = cfg.llm
        self.cache_dir = (ROOT / llm.get("cache_dir", ".cache/llm")).resolve()
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.timeout = float(llm.get("request_timeout_sec", 300))
        self.temperature = float(llm.get("temperature", 0.4))
        self.cpt = float(llm.get("chars_per_token", 3.2))
        self.role_max_tokens: dict[str, int] = dict(llm.get("max_tokens", {}))
        self.providers: list[tuple[str, dict[str, Any]]] = []
        wanted = providers or llm.get("providers", [])
        if unknown := sorted(set(wanted) - set(llm["models"])):
            raise SystemExit(f"unknown providers {unknown}; choose from {sorted(llm['models'])}")
        for name in wanted:
            pcfg = llm["models"][name]
            if os.environ.get(pcfg["key_env"]):
                self.providers.append((name, pcfg))
        self._last_call: dict[str, float] = {}
        self._window: dict[str, list[tuple[float, int]]] = {}
        self._exhausted: set[str] = set()
        self._lock = threading.Lock()
        self.usage = Usage()

    @property
    def available(self) -> list[str]:
        return [n for n, _ in self.providers]

    def describe(self) -> dict[str, Any]:
        roles = ("ideate", "spec", "code", "tests", "repair", "audit")
        return {name: {r: pcfg.get(r) for r in roles} for name, pcfg in self.providers}

    def max_tokens(self, role: str, pcfg: dict | None = None) -> int:
        """Completion budget for a role; a provider may override it ([llm.models.X.max_tokens])."""
        if pcfg is not None and role in pcfg.get("max_tokens", {}):
            return int(pcfg["max_tokens"][role])
        return int(self.role_max_tokens.get(role, 2048))

    def _chain(self) -> list[tuple[str, dict]]:
        return self.providers or [(n, self.cfg.llm["models"][n]) for n in self.cfg.llm.get("providers", [])]

    def char_budget(self, role: str) -> int:
        """Characters of prompt accepted by the provider that will answer next: the first whose daily quota for this
        role is not used up. Fallback providers with a smaller limit reject larger prompts and are skipped."""
        chain = self._chain()
        chain = [c for c in chain if not set(_models(c[1], role)) <= self._exhausted] or chain
        pcfg = chain[0][1] if chain else {}
        limit = int(pcfg.get("request_token_limit", 32000))
        return max(2000, int((limit - self.max_tokens(role, pcfg) - 150) * self.cpt))

    # ------------------------------------------------------------------ calls
    def chat(self, role: str, system: str, user: str, *, json_mode: bool = False, temperature: float | None = None,
             max_tokens: int | None = None, salt: str = "", meta: dict | None = None) -> str:
        """One answer from the first model in the chain that gives a complete one; `meta` receives the model name."""
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        temp = self.temperature if temperature is None else temperature
        errors: list[str] = []
        chain = self._chain()
        # 1) any cached answer from any model in the chain wins (replay)
        for _, pcfg in chain:
            mtok = max_tokens or self.max_tokens(role, pcfg)
            for model in _models(pcfg, role):
                cached = self._cache_get(self._cache_key(model, messages, temp, mtok, json_mode, salt))
                if cached is not None:
                    with self._lock:
                        self.usage.add(model, role, cached.get("usage", {}), cached=True)
                    if meta is not None:
                        meta["model"] = model
                    return cached["content"]
        if self.offline:
            raise LLMError(f"offline and no cached answer for role {role}")
        # 2) live calls down the fallback chain
        for name, pcfg in chain:
            if not os.environ.get(pcfg["key_env"]):
                errors.append(f"{name}: {pcfg['key_env']} not set")
                continue
            mtok = max_tokens or self.max_tokens(role, pcfg)
            for model in _models(pcfg, role):
                if model in self._exhausted:
                    continue
                key = self._cache_key(model, messages, temp, mtok, json_mode, salt)
                try:
                    try:
                        content, usage = self._post(name, pcfg, model, role, messages, temp, mtok, json_mode)
                    except Truncated:
                        # one retry with up to twice the completion budget, as far as the request limit allows
                        room = int(pcfg.get("request_token_limit", 10**9)) - self._estimate(messages)
                        bigger = min(mtok * 2, room)
                        if bigger < mtok * 1.25:
                            raise
                        log.info("llm %s: answer truncated, retrying with max_tokens=%d", model, bigger)
                        content, usage = self._post(name, pcfg, model, role, messages, temp, bigger, json_mode)
                except RequestTooLarge as exc:
                    errors.append(f"{model}: {exc}")
                    log.warning("llm %s: request too large (%s)", model, str(exc)[:160])
                    continue
                except LLMError as exc:
                    errors.append(f"{model}: {exc}")
                    log.warning("llm %s failed: %s", model, str(exc)[:200])
                    continue
                self._cache_put(key, {"model": model, "provider": name, "role": role, "content": content,
                                      "usage": usage})
                with self._lock:
                    self.usage.add(model, role, usage, cached=False)
                if meta is not None:
                    meta["model"] = model
                return content
        raise LLMError("all providers failed: " + "; ".join(errors)[-1500:])

    def chat_json(self, role: str, system: str, user: str, *, retries: int = 2, **kw: Any) -> Any:
        last_err = ""
        salt = kw.pop("salt", "")
        for attempt in range(retries + 1):
            extra = "" if attempt == 0 else f"\n\nYour previous answer was not valid JSON ({last_err}). Reply with one JSON object only."
            text = self.chat(role, system, user + extra, json_mode=True, salt=f"{salt}json{attempt}", **kw)
            try:
                return extract_json(text)
            except ValueError as exc:
                last_err = str(exc)[:200]
        raise LLMError(f"model did not return valid JSON: {last_err}")

    # --------------------------------------------------------------- plumbing
    def _await_capacity(self, name: str, model: str, pcfg: dict, need: int) -> None:
        """Reserve `need` tokens in the model's 60 s window and respect the provider's request spacing.
        Thread-safe: the lock is held only while checking and reserving, never while sleeping."""
        tpm = int(pcfg.get("tokens_per_minute", 10**9))
        min_interval = float(pcfg.get("min_interval_sec", 1.0))
        while True:
            with self._lock:
                now = time.time()
                win = self._window.setdefault(model, [])
                win[:] = [(t, n) for t, n in win if now - t < 61]
                used = sum(n for _, n in win)
                spacing = self._last_call.get(name, 0) + min_interval - now
                if (used + need <= tpm or not win) and spacing <= 0:
                    win.append((now, need))
                    self._last_call[name] = now
                    return
                sleep_for = max(spacing, 61 - (now - win[0][0]) if used + need > tpm and win else 0)
            if sleep_for > 5:
                log.info("llm %s: waiting %.0fs for the per-minute token window", model, sleep_for)
            time.sleep(max(0.2, sleep_for))

    def _post(self, name, pcfg, model, role, messages, temp, mtok, json_mode) -> tuple[str, dict]:
        url = pcfg["base_url"].rstrip("/") + "/chat/completions"
        body: dict[str, Any] = {"model": model, "messages": messages, "temperature": temp, "max_tokens": mtok}
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        if "gpt-oss" in model or name == "nvidia":
            body["reasoning_effort"] = pcfg.get("reasoning", "medium" if role in ("code", "repair") else "low")
        elif "qwen3" in model and name == "groq":
            body["reasoning_format"] = "hidden"
        elif name == "openrouter":
            effort = pcfg.get("reasoning", "low")
            body["reasoning"] = {"enabled": False} if effort == "off" else {"effort": effort}
        prompt_est = self._estimate(messages)
        limit = int(pcfg.get("request_token_limit", 10**9))
        if prompt_est + mtok > limit:
            raise RequestTooLarge(f"estimated {prompt_est}+{mtok} tokens > limit {limit}")
        headers = {"Authorization": f"Bearer {os.environ[pcfg['key_env']]}", "Content-Type": "application/json",
                   "User-Agent": "taskfactory/0.1", "X-Title": "taskfactory"}
        delay = 5.0
        for attempt in range(7):
            self._await_capacity(name, model, pcfg, prompt_est + mtok)
            stream = bool(pcfg.get("stream", False))
            req_body = dict(body, stream=True, stream_options={"include_usage": True}) if stream else body
            req = urllib.request.Request(url, data=json.dumps(req_body).encode(), headers=headers, method="POST")
            t0 = time.time()
            try:
                # with streaming the timeout bounds the gap between chunks, not the whole answer
                timeout = float(pcfg.get("stream_idle_timeout_sec", 300)) if stream else \
                    float(pcfg.get("request_timeout_sec", self.timeout))
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    if stream:
                        content, usage, finish = _read_sse(resp, deadline=t0 + float(pcfg.get("request_timeout_sec", 1800)))
                        payload = {"choices": [{"finish_reason": finish}], "usage": usage}
                    else:
                        payload = json.loads(resp.read().decode())
                        msg = payload["choices"][0]["message"]
                        content = msg.get("content") or ""
                usage = payload.get("usage", {}) or {}
                if isinstance(content, list):
                    content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
                content = _THINK.sub("", content).strip()
                log.info("llm %s %s: %d+%d tokens in %.0fs", model, role, int(usage.get("prompt_tokens") or 0),
                         int(usage.get("completion_tokens") or 0), time.time() - t0)
                finish = payload["choices"][0].get("finish_reason")
                if finish == "length":
                    raise Truncated(f"{'cut-off' if content else 'empty'} completion (finish_reason={finish})")
                if not content:
                    raise LLMError(f"empty completion (finish_reason={finish})")
                return content, usage
            except urllib.error.HTTPError as exc:
                detail = redact(exc.read().decode(errors="replace"))[:400]
                low = detail.lower()
                if exc.code == 413 or "request too large" in low or "reduce your message size" in low:
                    raise RequestTooLarge(detail) from exc
                if exc.code == 429 and ("per day" in low or "per-day" in low or "tpd" in low or "rpd" in low):
                    self._exhausted.add(model)
                    raise LLMError(f"daily quota exhausted: {detail[:200]}") from exc
                if exc.code in (429, 500, 502, 503, 504) and attempt < 6:
                    retry_after = exc.headers.get("retry-after")
                    try:
                        sleep_for = float(retry_after) if retry_after else delay
                    except ValueError:
                        sleep_for = delay
                    log.info("llm %s: HTTP %s, retrying in %.0fs", model, exc.code, sleep_for)
                    time.sleep(min(max(sleep_for, 2.0), 90))
                    delay = min(delay * 2, 90)
                    continue
                raise LLMError(f"HTTP {exc.code}: {detail}") from exc
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
                log.info("llm %s: connection problem after %.0fs (%s)", model, time.time() - t0, str(exc)[:120])
                if attempt < 3:
                    time.sleep(delay)
                    delay = min(delay * 2, 60)
                    continue
                raise LLMError(f"network error: {exc}") from exc
        raise LLMError("retries exhausted")

    def _estimate(self, messages: list[dict]) -> int:
        return int(sum(len(m["content"]) for m in messages) / self.cpt) + 50

    def _cache_key(self, model, messages, temp, mtok, json_mode, salt) -> str:
        blob = json.dumps([model, messages, temp, mtok, json_mode, salt], sort_keys=True)
        return hashlib.sha256(blob.encode()).hexdigest()

    def _cache_get(self, key: str) -> dict | None:
        p = self.cache_dir / key[:2] / f"{key}.json"
        if p.is_file():
            try:
                return json.loads(p.read_text())
            except json.JSONDecodeError:
                return None
        return None

    def _cache_put(self, key: str, value: dict) -> None:
        p = self.cache_dir / key[:2] / f"{key}.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(value, indent=1))


def _read_sse(resp, deadline: float) -> tuple[str, dict, str | None]:
    """Accumulate an OpenAI-style server-sent-event stream into (content, usage, finish_reason)."""
    parts: list[str] = []
    usage: dict = {}
    finish = None
    for raw in resp:
        if time.time() > deadline:
            raise LLMError("streamed answer exceeded the request deadline")
        line = raw.decode("utf-8", errors="replace").strip()
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            break
        try:
            chunk = json.loads(data)
        except json.JSONDecodeError:
            continue
        if chunk.get("usage"):
            usage = chunk["usage"]
        for choice in chunk.get("choices") or []:
            delta = choice.get("delta") or {}
            if delta.get("content"):
                parts.append(delta["content"])
            if choice.get("finish_reason"):
                finish = choice["finish_reason"]
    return "".join(parts), usage, finish


def _models(pcfg: dict, role: str) -> list[str]:
    v = pcfg.get(role, [])
    return [v] if isinstance(v, str) else list(v)


_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.S)


def extract_json(text: str) -> Any:
    """Parse the first JSON object in a model answer (tolerates fences and prose)."""
    text = text.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    for m in _FENCE.finditer(text):
        try:
            return json.loads(m.group(1))
        except json.JSONDecodeError:
            continue
    start = text.find("{")
    while start != -1:
        depth = 0
        in_str = False
        esc = False
        for i in range(start, len(text)):
            ch = text[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(text[start : i + 1])
                    except json.JSONDecodeError:
                        break
        start = text.find("{", start + 1)
    raise ValueError("no JSON object found")
