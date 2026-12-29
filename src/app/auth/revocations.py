"""The signed revocation list of papaia-lifecycle (security 1.12 no. 3; ASS-03-A3).

papaia-lifecycle writes `revocations.json`, its Ed25519 signature
`revocations.json.sig` and the public key `revocations.pub.pem` into one
volume and issues the list anew every 15 s. The core mounts that volume
read-only into the services the manifest names under `revocations:` and gives
its path in `PAPAIA_REVOCATIONS_DIR`. The kit's loader reads the three files
at least every 15 s and hands the list to the check chain (step 5): a listed
`sub` with `iat < since` is refused.

- Nothing published yet, or no mount (the core runs without the profile
  `lifecycle`): there is no list, and the step is skipped.
- A list that is there and has never verified: nobody can be checked, so
  every request is refused until one verifies (`RevocationsUnavailableError`).
- A later list that is missing, does not verify or is older than the one in
  force is not taken; the last good list stays, however old it gets.
- After a restore the core signs with a new key; the key is read with every
  list, so the new list is taken without a restart.
"""

from __future__ import annotations

from collections.abc import Mapping

from papaia_kit.authz import RevocationLoader

# The core's variable and mount path (`revocations:` of the manifest, generation 27).
CORE_DIR = "PAPAIA_REVOCATIONS_DIR"
# The module's own name for it, for a run outside the core.
OWN_DIR = "ASSIST_REVOCATIONS_DIR"


def loader_from_env(env: Mapping[str, str]) -> RevocationLoader:
    """The loader of `ASSIST_REVOCATIONS_DIR`, else of the folder the core names."""
    return RevocationLoader.from_env({CORE_DIR: env.get(OWN_DIR) or env.get(CORE_DIR) or ""})
