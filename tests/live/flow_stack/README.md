# papaia Flow beside the development stack

A copy of Flow's development stack that trusts the realm `papaia` of this
module's Keycloak, for the live tests of the workflow start (ADR 0029, 0031).
Flow's repository is read, never written; a development stack of Flow that
already runs is left alone (own project name, image tag, ports, addresses).

Needs `make dev-up` and a checkout of papaia Flow with the fields `examples`
and `digest` (Flow ADR 0112) and the conversation channel (Flow ADR 0150):
`bestellung-anlegen.yaml` declares `spec.conversation.startable`. `$OUT` is any directory outside the repository.

1. Realm: `uv run --locked python docker/dev/keycloak/setup_realm.py` creates
   the roles `flow-*`, the scope `person-id` and the client `flow-dev-cli`.
2. Networks, joined by this module's Keycloak under the name `keycloak`:

   ```sh
   docker network create papaia-assist-flow-front
   docker network create --internal --subnet 10.213.1.0/27 papaia-assist-flow-idp
   docker network connect --alias keycloak papaia-assist-flow-front papaia-assist-dev-keycloak-1
   docker network connect --alias keycloak papaia-assist-flow-idp papaia-assist-dev-keycloak-1
   ```

3. Stack: `render.py <flow repository> $OUT/compose.yml <person id of erik>`,
   an env file with the `FLOW_DEV_*` values Flow's `make-env.sh` names, then
   `docker compose -f $OUT/compose.yml --env-file $OUT/stack.env --profile flow up -d --build`.
4. Flow's realm setup: copy the three public key sets out of `flow-control`
   as Flow's `make dev-idp` does and run `flow-idp setup` with realm `papaia`
   and `default_scope_clients = ["flow-dev-cli"]`.
5. `scope_policy.py flow flow-sa-demo`: Flow's exchange policy otherwise
   refuses every token exchange of `assist-gate`
   (docs/upstream/papaia-flow/0004).
6. In Flow, as erik: folder `/demo` with a second owner, ben as reviewer,
   anna as runner; submit, approve (ben) and apply `bestellung-anlegen.yaml`.
7. Assist: `ASSIST_FLOW_URL=https://localhost:56843` and
   `ASSIST_FLOW_CA_FILE=<trust bundle of the stack's API>` before `make demo`;
   erik releases the workflow on the page "Abläufe".

Known gap: `flow-egress` does not start in the copy (its address list is a
mounted file of Flow with the original addresses). The workflow start does
not need it.
