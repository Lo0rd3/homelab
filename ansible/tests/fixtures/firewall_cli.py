#!/usr/bin/python3
"""Local command fixture. Never invokes a real firewall command.

Models filter transactions per iptables-restore(8): --noflush preserves other
chains, declared user chains are rebuilt, and COMMIT publishes staged rules.
"""

import copy
import json
import os
from pathlib import Path
import shlex
import sys


path = Path(os.environ["FIREWALL_STATE"])
state = json.loads(path.read_text())
trace = Path(os.environ["FIREWALL_TRACE"])


def observe():
    path.write_text(json.dumps(state))
    with trace.open("a") as stream:
        stream.write(json.dumps(state) + "\n")


def apply(chains, args):
    operation, chain, *rule = args
    if operation == "-N":
        if chain in chains:
            return 1
        chains[chain] = []
    elif operation == "-F":
        chains[chain] = []
    elif operation == "-C":
        return int(rule not in chains[chain])
    elif operation == "-I":
        chains[chain].insert(int(rule.pop(0)) - 1, rule)
    elif operation == "-A":
        chains[chain].append(rule)
    else:
        raise ValueError(args)
    return 0


def reject(rule):
    return (os.environ.get("FIREWALL_FAIL") == "deny" and
            "--dport 7474 -j DROP" in " ".join(rule))


args = sys.argv[1:]
if os.environ["FIREWALL_COMMAND"] == "iptables-restore":
    if set(args) != {"--wait", "--noflush"}:
        raise ValueError("The fixture requires a locked, non-flushing transaction")
    staged = copy.deepcopy(state["chains"])
    committed = False
    for line in sys.stdin:
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line == "*filter":
            continue
        if line == "COMMIT":
            if os.environ.get("FIREWALL_FAIL") == "commit":
                observe()
                sys.exit(1)
            state["chains"] = staged
            committed = True
        elif line.startswith(":"):
            chain, policy, counters = line[1:].split()
            if policy != "-":
                raise ValueError("Unexpected built-in chain declaration")
            staged[chain] = []
        else:
            rule = shlex.split(line)
            if reject(rule):
                observe()
                sys.exit(1)
            if apply(staged, rule):
                sys.exit(1)
        # Packets still see the old rules during every preparation step.
        observe()
    sys.exit(0 if committed else 1)

if args[:1] == ["--wait"]:
    args.pop(0)
if reject(args):
    observe()
    sys.exit(1)
result = apply(state["chains"], args)
observe()
sys.exit(result)
