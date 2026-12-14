"""Exercise the two published images with the Store's real Odoo data hooks.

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
    "amd64": (
        "c00ca9e1ae3aa3251c3418a48d02700aea06fd15f1e5562c4ce6c8f46d2cfcc9",
        "b0723200fff01c45666b9e642571cffb3392ebac59bc9e3ee664c3770e918b94",
    ),
    "aarch64": (
        "89f1215b2c5a7944064daa94ce5e27b9e71c826a67f2e6e09e5a3166ce1f4788",
        "2fc32fb533baf461282ee235a32f99dd4b68c4a0886da7fb77030d35a4817dfe",
    ),
}
CONFIG_HASHES = (
    "61df90078ebf25fa7e0a43000c4ded3d2eda75cddcd564c5ee6d0d5e145afba0",
    "1e2575e89a1b97f9e4b1068684a9ded4a06c87d5881c80228ce90670dd0d4f81",
)
VERSIONS = ("0.4.14", "0.4.15")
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
    return [f"ghcr.io/woowtech/woow-ha-odoo-{arch}@sha256:{digest}" for digest in DIGESTS[arch]]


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
    root = Path(os.environ["RUNNER_TEMP"])
    configs = [root / "previous.yaml", Path("odoo18ce/config.yaml")]
    require(tuple(sha256(p.read_bytes()).hexdigest() for p in configs) == CONFIG_HASHES, "config drift")
    images = references(arch)
    for image, version in zip(images, VERSIONS, strict=True):
        subprocess.run(["docker", "pull", "--quiet", image], check=True)
        (meta,) = json.loads(subprocess.check_output(["docker", "image", "inspect", image]))
        labels = meta["Config"]["Labels"]
        require(image in meta["RepoDigests"] and meta["Os"] == "linux"
                and meta["Architecture"] == {"amd64": "amd64", "aarch64": "arm64"}[arch]
                and labels["io.hass.arch"] == arch and labels["io.hass.version"] == version,
                "wrong image, architecture or version")
        print(f"Pulled {image} ({version}) on {platform.machine()}", flush=True)

    out = root / "published-odoo"
    out.mkdir()
    subprocess.run([
        sys.executable, ".ci-upgrade-tooling/.addon-sync/upgrade_runtime.py",
        "--name", "odoo18ce", "--addon-dir", "odoo18ce",
        "--old-image", images[0], "--old-config", configs[0],
        "--new-image", images[1], "--new-config", configs[1],
        "--report-dir", out, "--summary", os.environ["GITHUB_STEP_SUMMARY"],
    ], check=True)
    proof = verify(json.loads((out / "odoo18ce.json").read_text()), arch)
    print("PUBLISHED_UPGRADE_OK " + json.dumps(proof, sort_keys=True))


if __name__ == "__main__":
    main(sys.argv[1])
