import unittest

from python_proptest import Gen, example, for_all, settings
from tests_api.support.profiles import DECORATOR_SEEDS, RUN_COUNTS


class TestDecoratorCombinations(unittest.TestCase):
    def test_order_example_settings_for_all(self):
        counter = {"n": 0}

        @example(5)
        @settings(
            num_runs=RUN_COUNTS["decorator_example_settings"],
            seed=DECORATOR_SEEDS["example_then_settings"],
        )
        @for_all(Gen.int())
        def prop(x: int):
            counter["n"] += 1
            assert isinstance(x, int)

        prop()
        # examples run in addition to num_runs
        assert counter["n"] == RUN_COUNTS["decorator_example_settings"] + 1

    def test_order_settings_example_for_all(self):
        seen = []

        @settings(
            num_runs=RUN_COUNTS["decorator_settings_example"],
            seed=DECORATOR_SEEDS["settings_then_example"],
        )
        @example(1)
        @for_all(Gen.int())
        def prop(x: int):
            seen.append(x)
            assert isinstance(x, int)

        prop()
        # examples run in addition to num_runs
        assert len(seen) == RUN_COUNTS["decorator_settings_example"] + 1
        assert 1 in seen  # example ran

    def test_for_all_with_example_and_settings(self):
        hits = []

        @for_all(Gen.int())
        @example(7)
        @settings(
            num_runs=RUN_COUNTS["decorator_for_all_example_settings"],
            seed=DECORATOR_SEEDS["for_all_example_settings"],
        )
        def prop(x: int):
            hits.append(x)
            assert isinstance(x, int)

        prop()
        # examples run in addition to num_runs
        assert len(hits) == RUN_COUNTS["decorator_for_all_example_settings"] + 1
        assert 7 in hits

    def test_multiple_settings_last_wins(self):
        count = {"n": 0}

        @for_all(Gen.int())
        @settings(num_runs=RUN_COUNTS["decorator_last_wins"])
        @settings(num_runs=RUN_COUNTS["decorator_shadowed_settings"])
        def prop(x: int):
            count["n"] += 1
            assert isinstance(x, int)

        prop()
        # When stacking @settings above @for_all, the one closest to @for_all applies
        assert count["n"] == RUN_COUNTS["decorator_last_wins"]

    def test_unittest_method_with_example_and_settings(self):
        class C(unittest.TestCase):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.seen = []

            @for_all(Gen.int())
            @example(11)
            @settings(
                num_runs=RUN_COUNTS["decorator_unittest_method"],
                seed=DECORATOR_SEEDS["unittest_method"],
            )
            def test_m(self, x: int):
                self.seen.append(x)
                self.assertIsInstance(x, int)

        c = C()
        c.test_m()
        # examples run in addition to num_runs
        assert len(c.seen) == RUN_COUNTS["decorator_unittest_method"] + 1
        assert 11 in c.seen

    def test_pytest_style_method_with_example_and_settings(self):
        class C:
            def __init__(self):
                self.seen = []

            @for_all(Gen.int())
            @example(13)
            @settings(
                num_runs=RUN_COUNTS["decorator_pytest_method"],
                seed=DECORATOR_SEEDS["pytest_method"],
            )
            def test_m(self, x: int):
                self.seen.append(x)
                assert isinstance(x, int)

        c = C()
        c.test_m()
        # examples run in addition to num_runs
        assert len(c.seen) == RUN_COUNTS["decorator_pytest_method"] + 1
        assert 13 in c.seen

    def test_generator_mix(self):
        # Using generators with filters
        ints = Gen.int().filter(lambda x: True)
        strs = Gen.str(min_length=0, max_length=3)
        seen = []

        @for_all(ints, strs)
        @settings(
            num_runs=RUN_COUNTS["decorator_generator_mix"],
            seed=DECORATOR_SEEDS["generator_mix"],
        )
        @example(0, "")
        def prop(x: int, s: str):
            seen.append((x, s))
            assert isinstance(x, int) and isinstance(s, str)

        prop()
        # examples run in addition to num_runs
        assert len(seen) == RUN_COUNTS["decorator_generator_mix"] + 1
        assert (0, "") in seen

    def test_example_failure_preempts_random_runs_in_methods(self):
        class C(unittest.TestCase):
            @for_all(Gen.int())
            @example(0)
            @settings(num_runs=RUN_COUNTS["decorator_failure_guard"])
            def test_m(self, x: int):
                assert x > 0

        c = C()
        with self.assertRaises(AssertionError) as _:
            c.test_m()


if __name__ == "__main__":
    unittest.main()
