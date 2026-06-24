from openai_codex import Codex

api_key = ""

with Codex() as codex:
    codex.login_api_key(api_key=api_key)
    print(codex.account().account)