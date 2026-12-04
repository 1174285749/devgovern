"""JUnit XML is the kernel's technology-neutral test-result contract."""

from devkit.junit_results import parse_junit


def test_junit_failures_are_grouped_by_file(tmp_path):
    path = tmp_path / "junit.xml"
    path.write_text('''<testsuite><testcase classname="pkg.test_a" file="tests/test_a.py" name="test_ok" time="0.1"/><testcase classname="pkg.test_a" file="tests/test_a.py" name="test_bad" time="0.2"><failure>no</failure></testcase></testsuite>''', encoding="utf-8")

    summary = parse_junit(path)

    assert summary.failed_files == ("tests/test_a.py",)
    assert summary.failures_by_file["tests/test_a.py"] == ("pkg.test_a::test_bad",)
    assert summary.files_seen == ("tests/test_a.py",)
