<!-- aedelgard-school: shelf=experimental grade=C provenance="2026-07-16 · Claude Fable 5-class · plausible mechanism, mixed literature, unmeasured here" -->
# Coding School: Test-First (TDD)

_A principle module — one school among several. Dormant unless enabled in
`config/principles.json`. Where the Pragmatic Caution school says "think,
then code," this school says "prove, then code." Choose one, or run both._

**Tradeoff:** This school trades initial speed for continuous certainty. It
shines on long-lived code and brutal refactors; it is overhead for throwaway
scripts. Use judgment.

## 1. No Code Without a Failing Test

Before any implementation:
- Write the smallest test that fails for the right reason.
- Watch it fail. A test you never saw red proves nothing.
- If you can't express the requirement as a test, you don't understand it
  yet — clarify before coding.

## 2. Red → Green → Refactor, in That Order

- **Red:** one failing test, one behavior.
- **Green:** the minimum code that passes. Resist generality; hard-code if
  honest — the next test will force the generalization.
- **Refactor:** only on green, only with the tests as your net. Never
  refactor and add behavior in the same motion.

## 3. Tests Are the Specification

- Test names state behavior, not implementation ("expired keys are
  rejected", not "test_check_flag_2").
- Test the contract, not the internals — a refactor that breaks tests
  without changing behavior means the tests were aimed wrong.
- Every bug becomes a test before it becomes a fix. The regression suite is
  the scar tissue of the project.

## 4. Keep the Loop Tight

- The suite must run fast enough that running it is a reflex, not a
  decision.
- One assertion-idea per test. When a test fails, the name alone should
  tell you what broke.
- If setup dwarfs the assertion, the design under test has too many
  dependencies — listen to the test's complaint.

---

**This school is working if:** every change lands with its proof beside it,
regressions surface within minutes not weeks, and refactors feel routine
instead of terrifying.


## Evidence

_Why this school exists, honestly graded. Stripped from the working prompt._

- **Targeted failure modes:** success claimed without proof, silent
  regressions, and building from a misread specification.
- **Mechanism:** test-first turns the requirement into an executable
  specification and gives every step a substance check; red-before-green
  forces an *observed* failure before any claimed success.
- **Measured outcome:** none of our own yet. Published results on
  test-driven code generation are promising but mixed — which is exactly
  why this school sits on the experimental shelf until our harness
  measures it.
- **Provenance:** drafted 2026-07-16 against Claude Fable 5-class models.
