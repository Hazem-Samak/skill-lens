# Keep YAML booleans out of skill names

Status: Agreed

Authorization: The repository owner requested a reviewed plan, implementation, review and conditional merge for [#32](https://github.com/Hazem-Samak/skill-lens/issues/32).

Roster: Change Reviewer plans and reviews, Bob the Coder implements, using their configured OpenBot sessions as requested.

Reference: 2933f7cdb15383e497020931d0cf418379261bcf

Risk and review: High because a name can affect which skill an agent finds. Check parser compatibility and downstream identity separately.

Expected child tasks: One implementation handoff followed by Change Reviewer verification and PR review.

## Outcome

An unquoted YAML boolean in the name field leaves the optional parsed name unset. A user who wants the literal name `on` can quote it. Agents using frontmatter identity then use their existing fallback to the name of the shortcut, directory or standalone file stem when the field is unset. A quoted name remains a name.

## Evidence and boundary

Reviewed main at 42e7942def6e61a64da43f0727b18184cb7d85b6. In `skill_lens/core/parser.py`, both `parse_skill_document` and `parse_skill_bytes` call `_parse_skill_text`. Python accepts booleans as integers. With valid descriptions I reproduced all six unwanted conversions using the byte parser. The existing description guard already excludes booleans.

With a single sandboxed Codex skill named `toggle`, `name: on` made the resolver find `True` and miss `toggle`. An unset name restored `toggle` and dropped `True`.

The resolver and indexed lookup use each hit's alias when no frontmatter name exists. See `core/resolver.py` and `core/lookup.py` under `skill_lens/`. The Phase 2 F-05 decision also requires retaining usable names when the description is missing. Keep both consumers and the raw YAML dictionary intact. No changes to the YAML loader, scanner, agent definitions, cache, JSON shape or description rules.

## Implementation and regression cases

1. In `tests/test_parser.py`, use a temporary home and a directory called `toggle`. Parameterize unquoted `true`, `false`, `on`, `off`, `yes`, `no`. For each, compare document and captured-byte parsing of the same source. First demonstrate that current code returns a string where the test expects `None`.
2. Assert that the parsed name is exactly `None`, the raw header value is the expected boolean, directory identity remains `toggle`, the valid description and body survive, and status stays valid. Include a missing or boolean description to verify the missing-description path and its existing error code. Use a valid string name with a missing description as a positive control.
3. At the existing name conversion, exclude boolean instances before converting accepted strings, integers and floats. Retain the trim and empty-to-None behavior. Document the distinction between absent parsed name and the consumer's alias fallback beside this conversion. Keep the existing safe YAML decoding.
4. Pin these controls with literal expected values. Test quoted `"on"`, `"true"`, `"False"`, a padded name trimmed to `deploy`, whitespace alone yielding `None`, numeric zero yielding `"0"`, and a negative integer and decimal preserving their existing string forms. Null and collection names remain unset. Do not reject quoted boolean-like text or discard every falsey value.
5. Check an isolated Codex skill with a non-boolean directory alias and valid description. For both live and indexed resolution, its alias must be found and the accidental boolean-string identity must be absent. Use the existing resolution fixtures if needed. Do not force the directory name into the parser result.

## Verification and release decision

- Run `pytest -q tests/test_parser.py` and any focused identity test before and after the change. Verify the original failure is the incorrect identity.
- In isolation change one behavior at a time. Restore the original missing guard, reject only truthy booleans, drop zero, drop numeric support, reject quoted boolean-like strings, or return the directory name instead of None. Record which assertion catches each change and rerun clean after restoration.
- Run `pytest --cov=skill_lens`, `mypy`, `ruff check .` and `ruff format --check .` as a non-root user. Keep tests on mock homes. Record the revision, commands and outcomes.
- Review the issue branch before opening the PR. Link the PR with `Fixes #32`. Recheck the diff and automated checks at the final revision. Resolve any findings before merging.

## Review decisions

- A loader-wide change would also change descriptions and raw YAML types. Restrict the fix to the normalized name.
- Checking only for the strings True and False would break legitimate quoted names. Test types before conversion.
- Keeping the optional field unset preserves alias-specific choices even when several shortcuts share a target. Testing parser output alone would miss a consumer choosing the wrong alias.
