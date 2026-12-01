#!/usr/bin/env python3
"""Pre-seed ~/.jwt_tool/jwtconf.ini so jwt_tool skips its own first-run config bootstrap.

That bootstrap (createConfig() in jwt_tool.py) crashes on Python 3.14's stricter
configparser: it writes a "comment as a key with no value" containing a literal ":",
which configparser now rejects as the section delimiter. Confirmed by actually running
jwt_tool on this base image. This writes the same config schema (minus the comment-only
keys the tool never reads back) via the same configparser, so a valid file is already in
place and that broken code path never runs.
"""
import configparser
import os

p = os.path.expanduser("~/.jwt_tool")
os.makedirs(p, exist_ok=True)

c = configparser.ConfigParser(allow_no_value=True)
c.optionxform = str
c["crypto"] = {
    "pubkey": f"{p}/jwttool_custom_public_RSA.pem",
    "privkey": f"{p}/jwttool_custom_private_RSA.pem",
    "ecpubkey": f"{p}/jwttool_custom_public_EC.pem",
    "ecprivkey": f"{p}/jwttool_custom_private_EC.pem",
    "jwks": f"{p}/jwttool_custom_jwks.json",
}
c["customising"] = {
    "useragent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) jwt_tool",
    "jwks_kid": "jwt_tool",
}
c["services"] = {
    "jwt_tool_version": "2.3.0",
    "proxy": "False",
    "redir": "True",
    "jwksloc": "",
    "jwksdynamic": "",
    "httplistener": "",
}
c["input"] = {
    "wordlist": "jwt-common.txt",
    "commonHeaders": "common-headers.txt",
    "commonPayloads": "common-payloads.txt",
}
c["argvals"] = {
    k: ""
    for k in (
        "sigType", "targetUrl", "cookies", "key", "keyList", "keyFile", "headerLoc",
        "payloadclaim", "headerclaim", "payloadvalue", "headervalue", "canaryvalue",
        "header", "exploitType", "scanMode", "reqMode", "postData", "resCode",
        "resSize", "resContent",
    )
}
c["argvals"]["rate"] = "20"

with open(f"{p}/jwtconf.ini", "w") as f:
    c.write(f)

print(f"wrote {p}/jwtconf.ini")
