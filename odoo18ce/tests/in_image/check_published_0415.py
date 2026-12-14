"""Exercise the same published image before and after a cold restore with the Store's real Odoo data hooks.

Run on a clean, native GitHub-hosted Linux runner. Only the Supervisor is
simulated. Do not accept a tag, a locally built image or a startup-only report.
"""

import json
import os
import platform
import subprocess
import sys
from hashlib import sha256
from pathlib import Path


DIGESTS = {
    "amd64": "b0723200fff01c45666b9e642571cffb3392ebac59bc9e3ee664c3770e918b94",
    "aarch64": "2fc32fb533baf461282ee235a32f99dd4b68c4a0886da7fb77030d35a4817dfe",
}
CONFIG_HASH = "1e2575e89a1b97f9e4b1068684a9ded4a06c87d5881c80228ce90670dd0d4f81"
VERSIONS = ("0.4.15", "0.4.15")
CHECKS = {
    "seed": ["Odoo ready", "database created", "administrator logs in", "partner created",
             "attachment in filestore", "modules installed"],
    "verify": ["seed state readable", "Odoo ready", "database listed", "administrator logs in",
               "partner kept", "attachment kept", "database writable", "module update finished"],
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def references(arch):
    return [f"ghcr.io/woowtech/woow-ha-odoo-{arch}@sha256:{DIGESTS[arch]}"] * 2


def verify(report, arch):
    require(report["name"] == "odoo18ce" and report["passed"] is True and report["data_checked"] is True,
            "upgrade or data verification did not pass")
    require(report["hooks"] == ["seed", "verify"] and len(report["phases"]) == 2, "missing phases or hooks")
    evidence = []
    for row, side, version, image, hook in zip(
        report["phases"], ("old", "new"), VERSIONS, references(arch), CHECKS, strict=True
    ):
        require((row["phase"], row["version"], row["image"]) == (side, version, image), "wrong release")
        require(row["method"] == "ingress" and row["started"] is True, f"{side} ingress failed")
        (run,) = row["hooks"]
        require(run["hook"] == hook and run["phase"] == side and run["passed"] is True
                and run["reported"] is True and run["exit_code"] == 0 and run["report_error"] == "",
                f"missing or failed {hook} report")
        require([(c["name"], c["result"]) for c in run["checks"]] == [(n, "pass") for n in CHECKS[hook]],
                f"incomplete, skipped or failed {hook} checks")
        evidence.append({"version": version, "image": image, "ingress": True, hook: CHECKS[hook]})
    return {"arch": arch, "supervisor": "mock", "phases": evidence}


def main(arch):
    require(os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted", "requires a disposable hosted runner")
    require(platform.machine() == {"amd64": "x86_64", "aarch64": "aarch64"}[arch], "wrong native runner")
    config = Path("odoo18ce/config.yaml")
    require(sha256(config.read_bytes()).hexdigest() == CONFIG_HASH, "config drift")
    images = references(arch)
    for image, version in zip(images[:1], VERSIONS[:1], strict=True):
        subprocess.run(["docker", "pull", "--quiet", image], check=True)
        (meta,) = json.loads(subprocess.check_output(["docker", "image", "inspect", image]))
        labels = meta["Config"]["Labels"]
        require(image in meta["RepoDigests"] and meta["Os"] == "linux"
                and meta["Architecture"] == {"amd64": "amd64", "aarch64": "arm64"}[arch]
                and labels["io.hass.arch"] == arch and labels["io.hass.version"] == version,
                "wrong image, architecture or version")
        print(f"Pulled {image} ({version}) on {platform.machine()}", flush=True)

    import cold_0415
    report, record = cold_0415.run(images[0], config)
    proof = verify(report, arch)
    proof["cold"] = record
    print("PUBLISHED_COLD_RESTORE_OK " + json.dumps(proof, sort_keys=True))


if __name__ == "__main__":
    main(sys.argv[1])
