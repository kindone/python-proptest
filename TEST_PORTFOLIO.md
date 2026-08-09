# python-proptest Test Portfolio

## Portfolio Contract

The python-proptest suite protects a property-based testing library with both
function-style and decorator-style public APIs. The stable contracts are:

- Generators produce values inside their declared domains.
- Transforming generators preserve constraints through generation and shrinking.
- Shrink trees expose useful, deterministic simplification paths.
- Properties handle examples, matrices, generated runs, replay, shrinking,
  lifecycle hooks, settings, and failure reporting.
- Stateful properties preserve object/model agreement, callback behavior,
  action generation, shrinking, and reproduction data.
- Classification/statistics APIs collect per-run observations without leaking
  across property executions.
- Documentation examples remain executable and representative.
- Pytest and unittest integrations continue to run as public entry points.

Out of scope for a fast portfolio refresh:

- Rewriting the whole suite into a new layout in one step.
- Proving exact statistical distributions for every weighted generator.
- Preserving every historical test line when a clearer portfolio contract
  already covers the same behavior.

## Active Test Roots

`pytest.ini` and `pyproject.toml` should both point at:

- `tests_api`: lower-level public API contracts and focused regressions.
- `tests_integration`: cross-API behavior, decorator integration, docs examples,
  shrink topology, and compatibility-style checks.

Collection status from this pass:

- 88 test files.
- 1041 collected tests.
- About 19,889 lines across test files.

## Directory Inventory

| Directory | Files | Current role | Portfolio concern |
|---|---:|---|---|
| `tests_api/combinator` | 11 | map/filter/flat_map/chain/one_of/element_of/no_shrink/classification API contracts | Many inline run counts and seeds; good candidates for shared profile constants |
| `tests_api/generator` | 13 | primitive/container/float/string/unicode/aggregate/accumulate generator contracts | Strong float coverage; aggregate/accumulate split from richer integration cases |
| `tests_api/property` | 1 | core property runner, replay, lifecycle, shrink options, failures | Large mixed file; should eventually split by runner/reporting/shrink roles |
| `tests_api/property/stateful` | 1 | stateful API contracts and shrink retry options | Strong API layer; overlaps with integration stateful edge cases |
| `tests_api/shrinker` | 8 | primitive and container shrink regressions | Useful as focused regressions; some overlap with integration shrink topology |
| `tests_integration/combinator` | 9 | constraint preservation, transform chains, flat_map RNG/state, pair transforms | Strongest source for cross-cutting hardening tests; also the highest duplication risk |
| `tests_integration/core` | 4 | Option/Either/Try/Stream utility contracts | Stable, compact role |
| `tests_integration/decorators` | 8 | `for_all`, `example`, `matrix`, `settings`, standalone/function/method integration | Strong public API composition coverage; naming and run budgets need cleanup |
| `tests_integration/examples` | 3 | basic examples, decorator examples, docs drift | Valuable docs-drift layer; long files need clear ownership headers |
| `tests_integration/generator` | 13 | generator smoke/comprehensive/new/API/aggregate/accumulate coverage | Mixed migration-era names; needs consolidation or explicit role labels |
| `tests_integration/integration` | 3 | ported functionality, naming comparison, unittest integration | `ported` and naming-comparison tests are candidates for migration into clearer roles |
| `tests_integration/lib` | 1 | older combined core utility coverage | Candidate for subsumption by `tests_integration/core` |
| `tests_integration/property` | 4 | basic/stateful/stateful examples/stateful edge cases | Strong edge cases; overlap with API stateful tests should be mapped before deletion |
| `tests_integration/shrinker` | 8 | advanced shrinkable behavior, membership shrink, domain preservation, exact shrink-tree shapes | Strong compatibility layer; should keep exact fixtures separate from broad contracts |
| `tests_integration/statistics` | 1 | weighted distribution confidence and chi-square checks | Needs named sample budgets and confidence thresholds |

## Current Strong Coverage

- Float frontier and special-value probability validation:
  `tests_api/generator/test_float.py`.
- Property runner replay, lifecycle hooks, shrink retry options, and failure
  wrapping: `tests_api/property/test_property.py`.
- Stateful API and edge cases: `tests_api/property/stateful/test_stateful.py`
  plus `tests_integration/property/test_stateful_edge_cases.py`.
- Decorator/API composition: `tests_integration/decorators/`.
- Documentation drift: `tests_integration/examples/test_documentation_examples.py`.
- Constraint preservation under shrink:
  `tests_integration/combinator/test_constraint_preservation.py`.
- Dependent generator RNG/regeneration behavior:
  `tests_integration/combinator/test_flat_map_rng_preservation.py` and
  `tests_integration/combinator/test_flat_map_edge_cases.py`.
- Exact shrink-tree expectations:
  `tests_integration/shrinker/test_shrink_tree_expectations.py` and
  `tests_integration/shrinker/test_tuple_shrink_tree.py`.
- Classification/statistics reporting:
  `tests_api/combinator/test_classification.py`.

## Refresh Concerns

- `pyproject.toml` previously pointed pytest at `tests`, while the active suite
  lives in `tests_api` and `tests_integration`.
- Many tests use local numeric seeds, run counts, sample counts, and depth
  limits. Some are legitimate replay fixtures, but many should become named
  execution profiles or semantic constants.
- Several file names describe history rather than role: `comprehensive`, `new`,
  `ported`, `basic`, `examples`, and `lib`.
- Some integration files combine contracts, regressions, compatibility fixtures,
  and examples in one module.
- Broad exact-shape shrink tests are valuable, but should not be mixed with
  ordinary contract tests that only need structural preservation.

## Portfolio Role Taxonomy

Use names that describe the testing role:

- `contracts`: stable public API guarantees.
- `regressions`: named bugs, fixed counterexamples, or replay fixtures.
- `compatibility`: exact shrink tree, serialized output, or legacy behavior.
- `confidence`: statistical or sampling checks.
- `illustrations`: readable examples and documentation-like witnesses.
- `robustness`: invalid inputs, option validation, and failure boundaries.
- `integration`: pytest/unittest/decorator interaction surfaces.

Avoid naming files after migration history. If a test is called `ported` or
`new`, either rename it during consolidation or document why that historical
role is still meaningful.

## Single-Run Refresh Harness

When refreshing this suite, run the pass as a portfolio task:

1. Inventory files and classify each as `keep`, `migrate`, `subsume`, or
   `retire-later`.
2. For each `migrate`/`subsume` file, map the meaningful public coverage to a
   target role before editing code.
3. Extract repeated budgets and semantic domains into shared test-profile
   helpers before changing many tests.
4. Preserve exact compatibility fixtures separately from broad contracts.
5. Add deterministic examples or matrices near generated properties when they
   explain the claim.
6. Run collection first, then focused suites, then the full suite.
7. Record lessons and remaining ambiguities in this file before asking for a
   commit.

## Initial Consolidation Candidates

| Candidate | Suggested target | Reason |
|---|---|---|
| `tests_integration/combinator/test_constraint_preservation.py` | keep as `constraint_preservation_contracts` or split primitive/container/dependent | Strong hardening coverage, but repeated traversal helpers and fixed seeds should be centralized |
| `tests_integration/combinator/test_flat_map_rng_preservation.py` and `test_flat_map_edge_cases.py` | dependent generator replay/regression contracts | High-value RNG/regeneration checks; should share replay helpers and named seeds |
| `tests_integration/decorators/test_decorator_combinations.py`, `test_example_decorator.py`, `test_matrix_decorator.py` | property API composition contracts | Strong examples/matrix/settings ordering coverage; current tests mix storage details with public behavior |
| `tests_integration/shrinker/test_shrink_tree_expectations.py` and `test_tuple_shrink_tree.py` | shrink-tree compatibility contracts | Good exact fixtures; keep fixed seeds as named compatibility fixtures |
| `tests_integration/statistics/test_weighted_statistics.py` | weighted distribution confidence | Keep as confidence tests with named sample sizes, margins, and statistical thresholds |
| `tests_integration/integration/test_all_ported.py` | migrate/subsume into existing role files | Historical “ported” label should not remain the ownership boundary |
| `tests_integration/lib/test_lib.py` | subsume into `tests_integration/core` | Core utility behavior already has a clearer directory |

## Lessons Imported From jsproptest Refresh

- Start with a portfolio map before deleting or renaming tests.
- Keep execution budgets separate from semantic domains.
- Fixed seeds are acceptable for named replay or compatibility fixtures, but
  should not be anonymous exploration knobs.
- Constraint preservation and shrink existence are different claims.
- Dependent replay tests can be expensive; give them their own named profile.
- Exact compatibility tests should be small and deliberate.

## Refresh Log

- Added shared support profiles in `tests_api/support/profiles.py` for named
  replay seeds, run counts, sample counts, shrink limits, and statistical
  thresholds.
- Migrated weighted distribution checks to named sample and confidence profiles
  while preserving the existing distribution sizes and thresholds.
- Migrated decorator-combination run counts and seeds to named profiles without
  changing the original run counts.
- Migrated the flat_map RNG preservation tests to named replay seed/budget
  helpers and one shared shrink traversal helper.
- Migrated constraint-preservation checks to shared seeded-random, sample-count,
  boundary-search, and shrink traversal helpers without changing the existing
  file layout.
- Migrated tuple and cross-generator shrink-tree compatibility fixtures to
  named replay/search profiles while preserving the exact expected structures.
- Migrated generator random/reproducibility and chain-public-API checks to
  shared smoke, replay, distribution, and dependency-chain profiles.
- Converted `test_chain_simple.py` from a print-oriented demo script into
  focused pytest checks while keeping it in place for end-of-phase taxonomy
  decisions.
- Migrated comprehensive and basic generator contracts to shared sample/run
  profiles; kept domain constants local when they define the generated data
  shape rather than the execution budget.
- Migrated decorator API/run_for_all/example settings checks to named profiles
  and tied execution-count assertions to the same profile constants.
- Marked the historical umbrella role of `test_all_ported.py` by centralizing
  its seed and run-count choices, but left deletion/subsumption for the phase
  closeout.
- Migrated transform-combinator, aggregate/accumulate, combinator, property,
  primitive-generator, and shrink-domain tests to named profile budgets while
  preserving their existing roles and file layout.
- Widened `seeded_random` to accept Python-compatible non-integer seed values
  so string-seeded replay tests can use the same helper without losing intent.
- Migrated stateful API, aggregate/accumulate examples, basic examples,
  flat_map edge regressions, and float generator contracts to named profiles.
- Introduced `ACTION_COUNTS` for stateful sequence length so action budgets do
  not get confused with property run counts.
- Migrated pair-transform, constrained-pair-transform, and chain-combinator
  integration checks to compatibility seeds and named replay/sample profiles.
- Completed the remaining profile-normalization sweep across generator,
  combinator, shrinker, documentation, stateful-example, and shrink-affordance
  tests. The remaining literal-pattern matches are intentional: the shared
  `seeded_random` helper, explicit zero-run edge contracts, and semantic index
  loops over already-generated values.
