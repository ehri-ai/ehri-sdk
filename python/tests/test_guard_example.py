"""The shared-middleware example (examples/ehri_guard.py), with a stand-in client."""
import importlib.util
import pathlib
import sys

import pytest

from ehri import Decision

spec = importlib.util.spec_from_file_location("ehri_guard", pathlib.Path(__file__).parents[1] / "examples" / "ehri_guard.py")
guard_mod = importlib.util.module_from_spec(spec)
sys.modules["ehri_guard"] = guard_mod
spec.loader.exec_module(guard_mod)
EhriGuard = guard_mod.EhriGuard


def decision(kind, degraded=False):
    return Decision(decision=kind, trust_tag="unverified", findings=[], session_id="s", evaluation_id="e", degraded=degraded)


class FakeSession:
    def __init__(self, result):
        self.result = result

    def evaluate(self, **_):
        return self.result


class FakeClient:
    def __init__(self, result):
        self.sessions = type("S", (), {"start": lambda _s, *a, **k: FakeSession(result)})()


@pytest.mark.parametrize("kind,use,review,wrapped", [
    ("allow", True, False, False),
    ("flag", True, True, True),
    ("block", False, True, False),
])
def test_enforce_mode_applies_the_decision(kind, use, review, wrapped):
    g = EhriGuard("a", mode="enforce", client=FakeClient(decision(kind)))
    c = g.check(source="portal", content="hello")
    assert (c.use, c.needs_review) == (use, review)
    if use:
        assert ("untrusted_input" in c.content) == wrapped
    else:
        assert c.content is None


@pytest.mark.parametrize("kind", ["allow", "flag", "block"])
def test_shadow_mode_never_changes_behavior(kind):
    g = EhriGuard("a", mode="shadow", client=FakeClient(decision(kind)))
    c = g.check(source="portal", content="hello")
    assert c.use and c.content == "hello" and not c.needs_review
    assert c.decision.decision == kind


def test_outage_in_enforce_mode_withholds_the_input():
    c = EhriGuard("a", mode="enforce", client=FakeClient(decision("block", degraded=True))).check(source="x", content="y")
    assert not c.use and c.needs_review and c.decision.degraded


def test_mode_comes_from_the_environment_and_is_validated(monkeypatch):
    monkeypatch.setenv("EHRI_MODE", "enforce")
    assert EhriGuard("a", client=FakeClient(decision("allow"))).mode == "enforce"
    with pytest.raises(ValueError):
        EhriGuard("a", mode="loud", client=FakeClient(decision("allow")))


def test_source_names_are_escaped_in_the_wrapper():
    assert '"a&quot;b"' in guard_mod.wrap_untrusted('a"b', "text")
