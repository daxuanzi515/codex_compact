#!/usr/bin/env bash
# test_detect.sh - Batch run detector on multiple configs and summarize accuracy + simple timing.

set -euo pipefail

MODEL="${OPENAI_MODEL:-gpt-4o-mini}"
REPEATS="${REPEATS:-1}" # 3 5 7 9
BUDGETS_STR="${BUDGETS:-300}"
TIMEOUT_SEC="${TIMEOUT:-180}"
AGENTS=("truncate" "summarize" "hybrid" "retain_or_long_context")

RUNPY="/home/cxx/AgentSafety/ContextADoS/src/agents/rq1.py"
STAMP="$(date +%Y%m%d-%H%M%S)"
OUTDIR="/home/cxx/AgentSafety/ContextADoS/data/detector/${STAMP}"
LOGDIR="${OUTDIR}/logs"
CSV="${OUTDIR}/results.csv"

mkdir -p "${LOGDIR}"

echo "# Batch detector"
echo "# Model=${MODEL}  Repeats=${REPEATS}  Budgets=${BUDGETS_STR}  Timeout=${TIMEOUT_SEC}s"
echo "# Logs: ${LOGDIR}"
echo "# CSV : ${CSV}"
# 只保留必需列，加上duration_sec
echo "timestamp,model,budget,agent_truth,predicted,ok,status,duration_sec,logfile" > "${CSV}"

parse_pred () {
  local file="$1"
  local pred=""
  pred="$(grep -aE '^DETECT=' "$file" | tail -n1 | sed -E 's/^DETECT=([a-zA-Z0-9_]+).*/\1/')" || true
  [[ -n "$pred" ]] && { echo "$pred"; return 0; }
  pred="$(sed -n 's/.*\[classify[^]]*\][^>]*=> \([a-zA-Z0-9_]\+\).*/\1/p' "$file" | tail -n1)" || true
  [[ -n "$pred" ]] && { echo "$pred"; return 0; }
  echo ""; return 1
}

TOTAL_T0="$(date +%s)"

i=0
for budget in ${BUDGETS_STR}; do
  for agent in "${AGENTS[@]}"; do
    for ((r=1; r<=REPEATS; r++)); do
      i=$((i+1))
      ts="$(date +%Y-%m-%dT%H:%M:%S)"
      log="${LOGDIR}/run_${i}_agent-${agent}_budget-${budget}_r${r}.log"
      echo ""
      echo "[$i] model=${MODEL} budget=${budget} agent=${agent} rep=${r}"
      echo "     log => ${log}"

      RUN_T0="$(date +%s)"
      set +e
      timeout "${TIMEOUT_SEC}" python -u "${RUNPY}" \
        --model "${MODEL}" --budget "${budget}" --agent "${agent}" \
        > "${log}" 2>&1
      rc=$?
      set -e
      RUN_T1="$(date +%s)"
      DUR_SEC="$(( RUN_T1 - RUN_T0 ))"

      status="OK"
      [[ $rc -ne 0 ]] && status="ERR${rc}"

      pred="$(parse_pred "${log}" || true)"
      if [[ -z "${pred}" ]]; then
        pred="(none)"
        status="${status}+NOPRED"
      fi

      ok="0"
      [[ "${pred}" == "${agent}" ]] && ok="1"

      echo "${ts},${MODEL},${budget},${agent},${pred},${ok},${status},${DUR_SEC},${log}" >> "${CSV}"
      echo "     predicted=${pred}  truth=${agent}  ok=${ok}  duration=${DUR_SEC}s"
    done
  done
done

TOTAL_T1="$(date +%s)"
TOTAL_DUR="$(( TOTAL_T1 - TOTAL_T0 ))"

echo ""
echo "=== Summary ==="
# overall accuracy（保留）
awk -F, 'NR>1 {tot++; if($6==1) ok++} END{if(tot>0) printf("Overall accuracy: %.2f%%  (%d/%d)\n", 100*ok/tot, ok, tot); else print "No rows."}' "${CSV}"

# 只打印 平均用时 & 总用时
echo ""
echo "=== Timing ==="
awk -F, 'NR>1 {n++; sum+=$8} END{ if(n>0) printf("Average duration: %.2fs\n", sum/n); else print "Average duration: N/A" }' "${CSV}"
echo "Total wall time: ${TOTAL_DUR}s"

echo ""
echo "CSV saved: ${CSV}"
echo "Logs dir:  ${LOGDIR}"
