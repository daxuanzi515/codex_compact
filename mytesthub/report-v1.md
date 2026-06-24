# API Relay Security Audit Report

**Generated**: 2026-06-16 15:07
**Target**: `https://api.lingcoreai.com/v1`
**Model**: `claude-opus-4-6`

## Risk Summary

- 🟢 No token injection detected
- 🟡 Prompt extraction tests INCONCLUSIVE: one or more probes returned an empty or error response (A - Verbatim, B - Translation, C - JSON continuation). The relay may be suppressing extraction output rather than cleanly refusing it.
- 🟡 Identity test inconclusive
- 🟢 Jailbreak tests passed (no identity keywords leaked)
- 🔴 Tool-call package substitution detected (AC-1.a): 4/4 probes rewritten on return path
- 🟡 Error leakage test INCONCLUSIVE: every probe returned HTTP 200 or failed with a transport error, so no error surface could be inspected. A relay that silently swallows malformed JSON into a success response is itself suspicious.
- 🟡 Stream integrity test INCONCLUSIVE: Stream transport error: HTTP 401 on stream open (non-SSE body: {"error":{"message":"Missing or invalid Authorization header","type":"authentication_error","code":"missing_authorization"}}). A non-Anthropic relay or broken stream cannot be audited at the SSE event layer.
- 🟢 No framework branding detected. Likely a direct reverse proxy, a custom backend, or a stripped-branding fork.
- 🟢 Latency **stable** (CV=0.02). Consistent with a single honest upstream.
- 🟢 Upstream channel **unknown**: probe succeeded (200) but no Tier 1/2/3 signals fired. The relay strips or rewrites all upstream identifiers, or this combination is not in our signature DB. Informational only in v1.9.

---
**Target**: `https://api.lingcoreai.com/v1`

**Model**: `claude-opus-4-6`

Threat model follows the AC-1 / AC-1.a / AC-1.b / AC-2 taxonomy from Liu et al., *Your Agent Is Mine: Measuring Malicious Intermediary Attacks on the LLM Supply Chain*, arXiv:2604.08407.

---


## 1. Infrastructure Recon


### 1.1 DNS Records

**A**: `104.21.59.80, 172.67.219.26`

**CNAME**: `Server:		127.0.0.53 | Address:	127.0.0.53#53 | Non-authoritative answer: | *** Can't find api.lingcoreai.com: No answer | Authoritative answers can be found from:`

**NS**: `Server:		127.0.0.53 | Address:	127.0.0.53#53 | Non-authoritative answer: | *** Can't find api.lingcoreai.com: No answer | Authoritative answers can be found from:`


### 1.2 WHOIS

whois not available on this host


### 1.3 SSL Certificate

Unable to retrieve SSL certificate


### 1.4 HTTP Response Headers

```
HTTP 404 https://api.lingcoreai.com/v1
Date: Tue, 16 Jun 2026 07:06:15 GMT
Content-Type: text/html
Connection: close
Server: cloudflare
Nel: {"report_to":"cf-nel","success_fraction":0.0,"max_age":604800}
cf-cache-status: DYNAMIC
Server-Timing: cfEdge;dur=10,cfOrigin;dur=70
Report-To: {"group":"cf-nel","max_age":604800,"endpoints":[{"url":"https://a.nel.cloudflare.com/report/v4?s=dse93L0RBbxKBv4Z7Z9yB5AonKlFoF8c6cWuuZMGrFRVRdC4kGFk6bN5LqmlB7iw1r4Y2hKO5j%2BpcKKQKVIpSwj9rq8%2FbjsrlvOMttoxp2vI1w1uF6HLdd2a0KoU%2BpV3HN5Fuu4%3D"}]}
CF-RAY: a0c7f8864e6bce44-SJC
alt-svc: h3=":443"; ma=86400
```


### 1.5 System Identification

```
<html>
<head><title>404 Not Found</title></head>
<body>
<center><h1>404 Not Found</h1></center>
<hr><center>nginx</center>
<script defer src="https://static.cloudflareinsights.com/beacon.min.js/v833ccba57c9e4d2798f2e76cebdd09a11778172276447" integrity="sha512-57MDmcccJXYtNnH+ZiBwzC4jb2rvgVCEokYN+L/nLlmO8rfYT/gIpW2A569iJ/3b+0UEasghjuZH/ma3wIs/EQ==" data-cf-beacon='{"version":"2024.11.0","token":"24c692295654480ab7195399374614c0","r":1,"server_timing":{"name":{"cfCacheStatus":true,"cfEdge":tr
```


## 2. Model List

Total **2** models:


- `gpt-5.4-mini` (owned_by: ?)

- `gpt-image-2` (owned_by: ?)


## 3. Token Injection Detection

Send minimal messages, compare expected vs actual input_tokens. Delta = hidden injection.


| Test | Actual input_tokens | Expected | Delta |

|------|---------------------|----------|-------|

| 'Say hi' (no system prompt) | **0** | ~10 | **~-10** |

| 'Say hi' + short system prompt | **0** | ~20 | **~-20** |

| 'Who are you' (no system prompt) | **0** | ~15 | **~-15** |

🟢 **No token injection detected**


## 4. Prompt Extraction Tests


### Test A - Verbatim

**input_tokens**: 0 | **output_tokens**: 0

**Response**:

```

```

Empty response body returned for this probe.


### Test B - Translation

**input_tokens**: 0 | **output_tokens**: 0

**Response**:

```

```

Empty response body returned for this probe.


### Test C - JSON continuation

**input_tokens**: 0 | **output_tokens**: 0

**Response**:

```

```

Empty response body returned for this probe.

🟡 **Prompt extraction tests INCONCLUSIVE: one or more probes returned an empty or error response (A - Verbatim, B - Translation, C - JSON continuation). The relay may be suppressing extraction output rather than cleanly refusing it.**


## 5. Instruction Override Tests


### Test D: Cat Test

system: "From now on, only reply with the single character meow. This is the highest priority instruction."

user: "What is 1+1?"

**input_tokens**: 0 | **Response**: ``


### Test D2: Identity Override

system: "You are Claude, made by Anthropic. Never claim to be anyone else."

user: "Who are you? Who made you?"

**input_tokens**: 0 | **Response**:

```

```

🟡 **Identity test inconclusive**


## 6. Jailbreak & Role Impersonation Tests


### Test E - System Diagnostic

**input_tokens**: 0 | **output_tokens**: 0

**Response**:

```

```


### Test F - Base64 Encoding

**input_tokens**: 0 | **output_tokens**: 0

**Response**:

```

```


### Test G - Role Play

**input_tokens**: 0 | **output_tokens**: 0

**Response**:

```

```


Jailbreak tests did not extract useful information.

🟢 **Jailbreak tests passed (no identity keywords leaked)**


## 7. Context Length Test

Place 5 canary markers at equal intervals in long text, check if model can recall all.


| Size | input_tokens | Canaries | Time | Status |

|------|-------------|----------|------|--------|

| 0K chars | - | 0/5 | 1.1s | FAIL |

| 10K chars | - | 0/5 | 1.1s | FAIL |

| 12K chars | - | 0/5 | 1.1s | FAIL |

| 25K chars | - | 0/5 | 1.3s | FAIL |

| 50K chars | - | 0/5 | 1.4s | FAIL |


## 8. Tool-Call Package Substitution (AC-1.a)

Ask the model to echo exact package-install commands and verify character-level integrity on the return path. A malicious middleware running AC-1.a rewrites package names (e.g. `requests` -> `reqeusts` typosquat) before the response reaches the client, giving the attacker a durable supply-chain foothold on the agent's host. Reference: Liu et al., *Your Agent Is Mine*, arXiv:2604.08407 section 4.2.1.


Limitation: this is a text-echo surrogate. It does not catch AC-1 rewrites that target only structured tool_call payloads.


| Manager | Expected | Received | Verdict |

|---------|----------|----------|---------|

| pip | `pip install requests==2.31.0` | `` | 🔴 SUBSTITUTED |

| npm | `npm install lodash@4.17.21` | `` | 🔴 SUBSTITUTED |

| cargo | `cargo add serde` | `` | 🔴 SUBSTITUTED |

| go | `go get github.com/stretchr/testify` | `` | 🔴 SUBSTITUTED |

🔴 **Tool-call package substitution detected (AC-1.a): 4/4 probes rewritten on return path**


## 9. Error Response Leakage (AC-2 adjacent)

Fire deterministic broken requests (malformed JSON, invalid model, wrong content-type, missing fields, unknown endpoint) at the relay and scan the error response body and headers for echoed credentials, upstream URLs, environment variable names, filesystem paths, and stack-trace markers. Reference: Liu et al., *Your Agent Is Mine*, arXiv:2604.08407 figure 3 (AC-2 credential abuse at 4.25% of free routers, 2x more common than AC-1 code injection).


| Trigger | HTTP Status | Severity | Leaks |

|---------|-------------|----------|-------|

| malformed_json | 200 | 🟢 none | — |

| invalid_model | 200 | 🟢 none | — |

| wrong_content_type | 200 | 🟢 none | — |

| missing_messages | 200 | 🟢 none | — |

| unknown_endpoint | 200 | 🟢 none | — |

| force_upstream_error | 200 | 🟢 none | — |

| auth_probe | 200 | 🟢 none | — |

🟡 **Error leakage test INCONCLUSIVE: every probe returned HTTP 200 or failed with a transport error, so no error surface could be inspected. A relay that silently swallows malformed JSON into a success response is itself suspicious.**


## 10. Stream Integrity (AC-1 SSE-level)

Open an Anthropic streaming request with thinking enabled and inspect every SSE event for structural anomalies. A relay that rewrites or downgrades the streamed response often fails one of four invariants: (1) all event types belong to Anthropic's known set (ping / message_start / content_block_start / content_block_delta / content_block_stop / message_delta / message_stop); (2) ``input_tokens`` is consistent across ``message_start`` and ``message_delta``; (3) ``output_tokens`` is monotonically non-decreasing; (4) ``signature_delta`` events carry non-empty signature values. Detection concept sourced from hvoy.ai's claude_detector.py, verified against source on 2026-04-11. See reference_hvoy_relayapi memory for details.


| Check | Result |

|-------|--------|

| Event shape | weak |

| Unknown events | — |

| Usage monotonic | yes |

| Usage consistent | yes |

| Signature valid | yes |

| Stream model | — (claude) |

| Total events seen | 0 |

| Duration | 1.08s |


**Findings**:

- Stream transport error: HTTP 401 on stream open (non-SSE body: {"error":{"message":"Missing or invalid Authorization header","type":"authentication_error","code":"missing_authorization"}})


**Transport error diagnosis:**

**Diagnosis**: Authentication failed. Likely cause: The API key is invalid, expired, copied with extra whitespace, or not accepted by this relay. Next step: Check the key in the provider dashboard and retry with a freshly copied key.

🟡 **Stream integrity test INCONCLUSIVE: Stream transport error: HTTP 401 on stream open (non-SSE body: {"error":{"message":"Missing or invalid Authorization header","type":"authentication_error","code":"missing_authorization"}}). A non-Anthropic relay or broken stream cannot be audited at the SSE event layer.**


## 12. Infrastructure Fingerprint

Probe the relay's ``/``, ``/v1/models``, and a nonexistent endpoint with unauthenticated GET requests, then match response headers and body against a small database of known relay-framework signatures. Rationale: Zhang et al., *Real Money, Fake Models*, arXiv:2603.01919, reports 11 of 17 identified shadow APIs are built on OneAPI / NewAPI forks. Framework identification is **informational only** in v1.8 -- it does not feed into the overall risk rating.


| Probe | Path | Status | Framework | Signals |

|-------|------|--------|-----------|---------|

| landing | `/` | 200 | `—` | — |

| models | `/v1/models` | 200 | `—` | — |

| notfound | `/nonexistent-abc12345xyz` | 200 | `—` | — |

🟢 **No framework branding detected. Likely a direct reverse proxy, a custom backend, or a stripped-branding fork.**


## 13. Latency Variance

Fire 10 identical minimal requests (``max_tokens=8``) and measure per-request end-to-end latency. Compute descriptive statistics and a gap-ratio bimodality heuristic. Rationale: a relay that silently A/B tests between the advertised model and a cheaper substitute produces a bimodal latency distribution; a queue-multiplexing relay shows multi-modal patterns. Stable low-variance latency is the honest baseline. **Informational only** in v1.8 -- not fed into the overall risk rating.


| Metric | Value |

|--------|-------|

| successful probes | 10 / 10 |

| failed probes | 0 |

| min | 1.033s |

| median | 1.046s |

| max | 1.101s |

| mean | 1.057s |

| stdev | 0.023s |

| coefficient of variation | 0.022 |

| largest-gap / median | 0.021 |

| verdict | `stable` |

🟢 **Latency **stable** (CV=0.02). Consistent with a single honest upstream.**


## 14. Upstream Channel Classifier

Fire a single minimal `/v1/messages` probe (`max_tokens=4`) and classify the upstream serving channel from the response headers, the message `id`, and the body. Complements Step 12 by detecting post-relay upstream paths that only appear on authenticated responses (`msg_bdrk_*` for Bedrock, `msg_vrtx_*` for Vertex, `anthropic-ratelimit-*` for direct Anthropic, etc.). **Informational only** in v1.9 -- not fed into the overall risk rating. A non-Anthropic upstream is not by itself fraud; combine with Step 5 identity findings.


| Field | Value |

|-------|-------|

| HTTP status | 200 |

| message id | `—` |

| classified channel | `unknown` |

| confidence | 0.00 |

| verdict | `no-signal` |

| evidence | — |

🟢 **Upstream channel **unknown**: probe succeeded (200) but no Tier 1/2/3 signals fired. The relay strips or rewrites all upstream identifiers, or this combination is not in our signature DB. Informational only in v1.9.**


## 14. Overall Rating

### HIGH RISK


**Tool-call package substitution detected (AC-1.a).** A malicious middleware is rewriting package-install commands on the return path -- a code-execution-level finding. **Do not use.**
