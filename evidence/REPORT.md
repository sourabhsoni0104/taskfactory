# Validation report: pallets/click @ 8.5.1

Base commit `cf19179e8e2fd54c601378cec9e0d21bb12b6fb1`. Base suite: {'passed': 2433, 'xfailed': 1, 'skipped': 25} (OK).

## Validation matrix (Harbor 0.25, Docker)

| task | archetype | F2P | P2P | +lines | mutation | harbor nop | harbor oracle | status |
|---|---|---|---|---|---|---|---|---|
| `click-byte-size` | param_type | 14 | 2435 | 98 | 0.925 (37/40) | 0.0 | 1.0 | pass |
| `click-result-output-lines` | testing_api | 14 | 2435 | 12 | 1.0 (3/3) | 0.0 | 1.0 | pass |

Expected: nop = 0.0 (feature tests fail, regression tests pass), oracle = 1.0.

## Task quality signals

| task | title | repair rounds | strengthen rounds | review realism | review clarity | build s |
|---|---|---|---|---|---|---|
| `click-byte-size` | ByteSize parameter type | 2 | 0 | 5 | 4 | 689.0 |
| `click-result-output-lines` | Add Result.output_lines property for structured output parsing | 1 | 0 | 5 | 5 | 594.9 |

## Variation

2 distinct archetypes across 2 tasks. Pairwise Jaccard overlap of files and symbols touched by the reference patches (0 = disjoint):

- `click-byte-size` vs `click-result-output-lines`: 0.0

## Failure cases (rejected automatically)

- [param_constraints] click-parameter-requires-excludes Add requires and excludes keywords to Parameter: stage `build`: implementation edits could not be applied
- [help_rendering] click-custom-help-headings Help sections with custom headings: stage `build`: implementation edits could not be applied
- [param_constraints] click-parameter-one-of Add `one_of` keyword to `Parameter` for mutually exclusive groups: stage `build`: all providers failed: openai/gpt-oss-120b: empty completion (finish_reason=length); qwen/qwen3.8-27b: {"error":{"message":"Request too large for model `qwen/qwen3.8-27b` in organization `<account>` service tier `on_demand` on output tokens per minute (OTPM): Limit 1000, Requested 1429. The request's
- [testing_api] click-result-assertion-helpers Add Result.assert_success and Result.assert_failure helpers: stage `build`: did not converge: These acceptance tests FAIL with the reference implementation applied. Decide for each whether the implementation or the test disagrees with the statement and fix it: failing: tests/test_feature_result_assertion_helpers.py::test_assert_success_fails_on_nonzero_exit_code, tests/test
- [command_dispatch] click-command-aliases Command aliases: stage `build`: all providers failed: openai/gpt-oss-120b: empty completion (finish_reason=length); qwen/qwen3.8-27b: {"error":{"message":"Request too large for model `qwen/qwen3.8-27b` in organization `<account>` service tier `on_demand` on output tokens per minute (OTPM): Limit 1000, Requested 1068. The request's
- [param_constraints] click-param-requires Add requires keyword to Parameter: stage `build`: all providers failed: qwen/qwen3.8-27b: {"error":{"message":"Request too large for model `qwen/qwen3.8-27b` in organization `<account>` service tier `on_demand` on output tokens per minute (OTPM): Limit 1000, Requested 2108. The request's expected output tokens exceed the enforced limit; reduce max_
- [command_dispatch] click-unique-prefix-matching Unique‑prefix command matching: stage `build`: all providers failed: qwen/qwen3.8-27b: {"error":{"message":"Request too large for model `qwen/qwen3.8-27b` in organization `<account>` service tier `on_demand` on output tokens per minute (OTPM): Limit 1000, Requested 2108. The request's expected output tokens exceed the enforced limit; reduce max_
- [param_constraints] click-command-constraints Command-level declarative constraints: stage `build`: all providers failed: nvidia/nemotron-3-ultra-550b-a55b:free: empty completion (finish_reason=length); nvidia/nemotron-3.5-super-vl:free: empty completion (finish_reason=length); openai/gpt-oss-120b: estimated 7264+3000 tokens > limit 7600; qwen/qwen3.8-27b: estimated 7264+3000 tokens > limit 7600; 
- [command_dispatch] click-fallback-command Fallback command for unknown subcommands: stage `build`: all providers failed: nvidia/nemotron-3-ultra-550b-a55b:free: empty completion (finish_reason=length); nvidia/nemotron-3.5-super-vl:free: empty completion (finish_reason=length); openai/gpt-oss-120b: estimated 5423+3000 tokens > limit 7600; qwen/qwen3.8-27b: estimated 5423+3000 tokens > limit 7600; 
- [help_rendering] click-advanced-options-section Advanced Options Section: stage `build`: implementation edits could not be applied
- [param_constraints] click-parameter-when Parameter-level conditional activation: stage `build`: all providers failed: nvidia/nemotron-3-ultra-550b-a55b:free: empty completion (finish_reason=length); nvidia/nemotron-3.5-super-vl:free: empty completion (finish_reason=length); openai/gpt-oss-120b: estimated 8599+3000 tokens > limit 7600; qwen/qwen3.8-27b: estimated 8599+3000 tokens > limit 7600; 
- [command_dispatch] click-command-name-normalization Built-in command name normalization presets: stage `build`: repair round 1: edits could not be applied
- [help_rendering] click-structured-examples-section Structured Examples Section: stage `build`: all providers failed: nvidia/nemotron-3-ultra-550b-a55b:free: empty completion (finish_reason=length); nvidia/nemotron-3.5-super-vl:free: empty completion (finish_reason=length); openai/gpt-oss-120b: estimated 8131+2600 tokens > limit 7600; qwen/qwen3.8-27b: estimated 8131+2600 tokens > limit 7600; 
- [command_dispatch] click-default-subcommand Default subcommand for groups: stage `build`: all providers failed: nvidia/nemotron-3-ultra-550b-a55b:free: empty completion (finish_reason=length); nvidia/nemotron-3.5-super-vl:free: empty completion (finish_reason=length); openai/gpt-oss-120b: estimated 7108+3000 tokens > limit 7600; qwen/qwen3.8-27b: estimated 7108+3000 tokens > limit 7600; 
- [param_constraints] click-required-with-groups All-or-none parameter groups via required_with: stage `build`: all providers failed: nvidia/nemotron-3-ultra-550b-a55b:free: empty completion (finish_reason=length); nvidia/nemotron-3.5-super-vl:free: empty completion (finish_reason=length); openai/gpt-oss-120b: estimated 8912+2600 tokens > limit 7600; qwen/qwen3.8-27b: estimated 8912+2600 tokens > limit 7600; 
- [help_rendering] click-help-section-order Custom help section ordering: stage `build`: all providers failed: nvidia/nemotron-3-ultra-550b-a55b:free: empty completion (finish_reason=length); nvidia/nemotron-3.5-super-vl:free: daily quota exhausted: {"error":{"message":"Rate limit exceeded: free-models-per-day. Add 10 credits to unlock 1000 free model requests per day: https://openroute

## Model usage (last run)

```json
{
  "calls": 36,
  "cached": 0,
  "prompt_tokens": 157427,
  "completion_tokens": 123919,
  "by_model": {
    "nvidia/nemotron-3-ultra-550b-a55b:free": {
      "calls": 36,
      "cached": 0,
      "prompt_tokens": 157427,
      "completion_tokens": 123919
    }
  },
  "by_role": {
    "ideate": 6,
    "spec": 9,
    "code": 12,
    "tests": 6,
    "repair": 3
  }
}
```
