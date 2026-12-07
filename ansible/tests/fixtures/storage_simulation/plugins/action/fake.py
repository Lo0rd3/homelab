"""Controller-only disk simulation. Never executes a command or opens a device."""

import json
import os
from pathlib import Path

from ansible.plugins.action import ActionBase


class ActionModule(ActionBase):
    TRANSFERS_FILES = False
    _requires_connection = False

    def run(self, tmp=None, task_vars=None):
        state_path = Path(os.environ["STORAGE_SIMULATION_STATE"])
        state = json.loads(state_path.read_text())
        kind = self._task.args["kind"]
        args = {k: v for k, v in self._task.args.items() if k != "kind"}
        state["trace"].append([kind, args])
        result = {"changed": False}
        try:
            if kind == "command":
                result.update(self.command(args["argv"], state))
                result["stdout_lines"] = result.get("stdout", "").splitlines()
                result["failed"] = result["rc"] != 0
            elif kind == "stat":
                if args["path"] == "/dev/fake-media":
                    result["stat"] = {"exists": True, "isblk": state["block_device"]}
                elif args["path"].endswith("-part1"):
                    result["stat"] = {"exists": state["partition"]}
                else:
                    raise ValueError("Unexpected stat")
            elif kind == "wait_for":
                if not state["partition"]:
                    raise ValueError("Partition was not created")
            elif kind == "file":
                state["directory"] = args["path"]
            elif kind == "mount":
                if args["src"] != "UUID=fake-media-uuid" or not state["filesystem"]:
                    raise ValueError("Invalid filesystem mount")
                state["mount"] = args
            else:
                raise ValueError("Unknown simulated module")
        except ValueError as error:
            result.update(failed=True, msg=str(error))
        state_path.write_text(json.dumps(state))
        return result

    def command(self, argv, state):
        executable, *args = argv
        if executable in state["missing"]:
            return {"rc": 127, "stdout": "", "stderr": "Missing fake utility"}
        if "--help" in args or args[:1] == ["help"] or args == ["-V"]:
            if executable in state["unsupported"]:
                return {"rc": 1, "stdout": "", "stderr": "Unsupported behavior"}
            return {"rc": 0, "stdout": state.get("help_output", "--match-tag --output")}
        if executable == "readlink":
            return {"rc": 0, "stdout": "/dev/fake-media"}
        if executable == "lsblk":
            if "--inverse" in args:
                output = "/dev/fake-media" if state["root_disk"] else "/dev/fake-root"
            elif "--nodeps" in args:
                output = state["device_type"]
            else:
                output = "disk\npart" if state["partition"] else "disk"
            return {"rc": 0, "stdout": output}
        if executable == "findmnt":
            return {"rc": 0, "stdout": "/dev/fake-root-part1"}
        if executable == "blkid":
            if executable in state["unsupported"]:
                return {"rc": 4, "stdout": "", "stderr": "Unsupported --match-tag"}
            tag = args[args.index("--match-tag") + 1]
            values = {
                "TYPE": "ext4" if state["filesystem"] else "",
                "LABEL": "media" if state["filesystem"] else "",
                "UUID": "fake-media-uuid" if state["filesystem"] else "",
            }
            return {"rc": 0 if state["filesystem"] else 2, "stdout": values[tag]}
        if executable == "wipefs":
            state["partition"] = state["filesystem"] = False
        elif executable == "parted":
            state["partition"] = True
        elif executable == "partprobe":
            pass
        elif executable == "mkfs.ext4":
            if not state["partition"]:
                raise ValueError("Formatting before partitioning")
            state["filesystem"] = True
        elif executable == "pvesm":
            if args[0] == "status":
                return {
                    "rc": 0 if state["registered"] else 1,
                    "stdout": "media dir active" if state["registered"] else "",
                }
            if args[0] != "add" or not state.get("mount"):
                raise ValueError("Invalid storage registration")
            state["registered"] = True
        elif executable == "grep":
            if not state["registered"]:
                raise ValueError("Storage configuration missing")
            return {"rc": 0, "stdout": "dir: media\n path /mnt/pve/media\n content images"}
        else:
            raise ValueError("Unknown fake command: " + executable)
        return {"rc": 0, "stdout": ""}
