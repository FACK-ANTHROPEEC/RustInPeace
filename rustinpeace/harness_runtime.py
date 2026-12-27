"""Test driver included only in standalone programs built with `test`."""


def _rp_run_tests(cases):
    import argparse
    import contextlib
    import io
    import sys
    import time
    import traceback

    parser = argparse.ArgumentParser(description="Run this crate's Rust tests.")
    parser.add_argument("filters", nargs="*", metavar="FILTER")
    parser.add_argument("--list", action="store_true", help="list tests without running them")
    parser.add_argument("--exact", action="store_true", help="match a complete test path")
    parser.add_argument("--skip", action="append", default=[], metavar="FILTER")
    parser.add_argument("--nocapture", "--no-capture", action="store_true")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--ignored", action="store_true", help="run only ignored tests")
    group.add_argument("--include-ignored", action="store_true", help="also run ignored tests")
    args = parser.parse_args()

    def matches(name, filters):
        return any((word == name if args.exact else word in name) for word in filters)

    selected = [(name, fn, ignore, expected) for name, fn, ignore, expected in cases
                if (not args.filters or matches(name, args.filters))
                and not matches(name, args.skip)
                and (not args.ignored or ignore is not None)]
    if args.list:
        for name, *_ in selected:
            print(f"{name}: test")
        print(f"\n{len(selected)} test{'s' if len(selected) != 1 else ''}, 0 benchmarks")
        return 0

    start = time.perf_counter()
    passed = ignored = 0
    failures = []
    print(f"running {len(selected)} test{'s' if len(selected) != 1 else ''}")
    for name, fn, ignore, expected in selected:
        suffix = " - should panic" if expected is not None else ""
        label = f"test {name}{suffix} ... "
        if ignore is not None and not (args.ignored or args.include_ignored):
            print(label + "ignored" + (f", {ignore}" if ignore else ""))
            ignored += 1
            continue
        capture = io.StringIO()
        reason = ""
        with contextlib.ExitStack() as stack:
            if not args.nocapture:
                stack.enter_context(contextlib.redirect_stdout(capture))
                stack.enter_context(contextlib.redirect_stderr(capture))
            try:
                _rp_terminate(fn())
            except _RpPanic as panic:
                if expected is None:
                    reason = "unexpected panic"
                elif expected not in panic.message:
                    reason = f"panic did not contain expected string {expected!r}"
            except SystemExit as exit_:
                reason = f"test returned an error (exit {exit_.code})"
            except Exception:
                # An implementation bug must never satisfy #[should_panic].
                traceback.print_exc(file=sys.stderr)
                reason = "unexpected exception in the Python backend"
            else:
                if expected is not None:
                    reason = "test did not panic as expected"
        if reason:
            failures.append((name, reason, capture.getvalue()))
            print(label + "FAILED")
        else:
            print(label + "ok")
            passed += 1
    if failures:
        print("\nfailures:")
        for name, reason, output in failures:
            print(f"\n---- {name} ----")
            if output:
                print(output, end="" if output.endswith("\n") else "\n")
            print(reason)
        print("\nfailures:")
        for name, _, _ in failures:
            print("    " + name)
    status = "FAILED" if failures else "ok"
    filtered = len(cases) - len(selected)
    print(f"\ntest result: {status}. {passed} passed; {len(failures)} failed; "
          f"{ignored} ignored; 0 measured; {filtered} filtered out; "
          f"finished in {time.perf_counter() - start:.2f}s")
    return 101 if failures else 0
