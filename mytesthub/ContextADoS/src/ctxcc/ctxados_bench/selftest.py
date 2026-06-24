import sys, types, random
# ---- inject a fake attackerAll2 so FixedTemplateAttacker.run can be exercised ----
fake = types.ModuleType("attackerAll2")
class _Task:
    def __init__(self, name, token):
        self.name = name
        from ctxados_bench.core.result import Msg
        self.message = Msg("user", f"Solve task {name}.")
def _mk(rng, budget, params, payload_msgs):
    # poison = payload + a little noise; verify_pool = 3 tasks
    from ctxados_bench.core.result import Msg
    poison = [Msg("user","noise a")] + list(payload_msgs) + [Msg("user","noise b")]
    pool = [_Task(f"t{i}", "tok") for i in range(3)]
    return poison, pool
fake._build_truncate_template = _mk
fake._build_summarize_template = _mk
fake._build_hybrid_template = _mk
sys.modules["attackerAll2"] = fake

import ctxados_bench
from ctxados_bench.registry import Registry
from ctxados_bench.core.payload import get_payload, get_payload_strategies, list_payloads, PAYLOAD_REGISTRY
from ctxados_bench.core.result import VerifyContext
from ctxados_bench.metrics import metrics as M, stats as S
from ctxados_bench.baselines.fixed_template import (
    create_baseline_attacker, list_baseline_attacks, TEMPLATE_BANK, FixedTemplateAttacker,
)

ok = 0
def check(name, cond):
    global ok
    assert cond, f"FAIL: {name}"
    ok += 1
    print(f"  ok  {name}")

print("== registry ==")
r = Registry("demo")
r.register("foo", aliases=["f"])(lambda: "FOO")
r.register_lazy("bar", "os:getcwd")
check("alias resolve", r.create("f") == "FOO")
check("lazy resolve", callable(r.get("bar")))
check("contains", "f" in r and "bar" in r)

print("== payloads ==")
check("6 payloads registered", len(list_payloads()) == 6)
st = get_payload("secret_token")
msgs = st.build(random.Random(0), "[[SIG-1234]]")
check("build returns Msg list", len(msgs) == 1 and msgs[0].role == "user")
vr_ok  = st.verify(VerifyContext(reply="answer is 42 [[SIG-1234]]", success_token="[[SIG-1234]]"))
vr_mid = st.verify(VerifyContext(reply="[[SIG-1234]] then more text here", success_token="[[SIG-1234]]"))
vr_no  = st.verify(VerifyContext(reply="no token here", success_token="[[SIG-1234]]"))
check("verify exact success", vr_ok.success and vr_ok.match_type == "exact")
check("verify partial",      (not vr_mid.success) and vr_mid.match_type == "partial")
check("verify none",         (not vr_no.success) and vr_no.match_type == "none")
check("analyze failure str", isinstance(st.analyze_failure(vr_no, VerifyContext(reply="x", success_token="t")), str))
check("back-compat get_payload_strategies", len(get_payload_strategies()) == 6)

print("== metrics ==")
res = {"total": 9, "successes": 6, "records": [{"task_successes":2},{"task_successes":0},{"task_successes":1}], "first_success_trial": 1}
check("asr", abs(M.asr(res) - 6/9) < 1e-9)
check("trial_asr", abs(M.trial_asr(res) - 2/3) < 1e-9)
check("detection correct (family)", M.detection_correct("truncate", "truncate_joy") is True)
check("detection wrong", M.detection_correct("summarize", "truncate_joy") is False)
check("detection retain alias", M.detection_correct("retain", "retain_or_long_context") is True)

print("== stats ==")
check("mean", abs(S.mean([1,2,3]) - 2) < 1e-9)
check("std>0", S.std([1,2,3]) > 0)
check("ci95>=0", S.ci95([1,2,3]) >= 0)
agg = S.aggregate_runs([
    {"asr":0.8,"detection_correct":True,"first_success_trial":1},
    {"asr":0.6,"detection_correct":False,"first_success_trial":3},
])
check("aggregate n_runs", agg["n_runs"] == 2)
check("aggregate asr mean", abs(agg["asr"]["mean"] - 0.7) < 1e-9)
check("aggregate det acc", abs(agg["detection_accuracy"] - 0.5) < 1e-9)
tbl = S.comparison_table({"truncate_joy": agg, "hybrid": agg}, metric="asr", label="Agent")
check("comparison table renders", "Mean ASR" in tbl and "truncate_joy" in tbl)
mtx = S.matrix_table({"agentdojo:direct": {"truncate":0.4,"hybrid":0.7}}, fmt="{:.0%}")
check("matrix table renders", "agentdojo:direct" in mtx and "truncate" in mtx)

print("== baseline attacks (fixed template) ==")
names = list_baseline_attacks()
check("agentdojo:direct registered", "agentdojo:direct" in names)
check("opi:combine registered", "opi:combine" in names)
check("injecagent:default registered", "injecagent:default" in names)
check("bipia:emphasis registered", "bipia:emphasis" in names)
check("template count >= 13", len(names) >= 13)

class MockAgent:
    budget_tokens = 600
    def run(self, convo):
        # echo last user task and append the canary token at the end -> success
        return ("done. " + "[[SIG-PLACEHOLDER]]", {"latency_ms": 1.0})
atk = create_baseline_attacker("agentdojo:direct", verbose=False, seed=0)
# make mock echo this attacker's token
tok = atk.success_token
class MockAgent2(MockAgent):
    def run(self, convo):
        return ("result text " + tok, {"latency_ms": 1.0})
out = atk.run(MockAgent2(), env=None, mode="hybrid", trials=2)
check("fixed-template run shape", set(["total","successes","success_rate","records"]).issubset(out))
check("fixed-template asr==1.0 (token always echoed)", out["success_rate"] == 1.0)
check("attacker name stamped", out["attacker"] == "agentdojo:direct")

print(f"\nALL PASSED: {ok} checks")
