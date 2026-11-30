# Vorschlag papaia-flow 0004: Austausch-Regel nur für Flows eigene Clients

**Stand des Ziels:** papaia-flow `64c8b3e`. **Patch:** keiner. **Status:** nicht angenommen.

`flow-idp setup` legt im Realm die Client-Regel `flow-downscope` an. Ihre
einzige Bedingung ist die Grant-Art Token-Austausch; sie gilt damit für jeden
Client des Realms. Der Ausführer weist jeden Austausch ab, der einen Scope
verlangt, den das Ausgangs-Token nicht trägt.

In einem gemeinsamen Realm trifft das andere Module. `assist-gate` tauscht die
Freigabe der Person gegen ein Token für genau eine Zielgruppe und verlangt
dafür deren Scope (`aud-papaia-connections`, `aud-flow`). Nach `flow-idp setup`
meldet Keycloak dafür `invalid_scope` mit `client_policy_error`; Postfach,
Kalender und der Ablaufstart fallen aus (beobachtet am 19.11.2026, Keycloak
26.7.0, Realm `papaia`).

Vorschlag: Die Regel bekommt eine zweite Bedingung, die sie auf Flows Clients
begrenzt, etwa `client-roles` mit einer Client-Rolle, die `flow-idp setup` am
Client `flow` und an den Dienstkonten der Abläufe anlegt. `flow-doctor` prüft
dann Regel und Rolle.

**Bis zur Annahme:** `tests/live/flow_stack/scope_policy.py` ergänzt die
Bedingung im Entwicklungs-Realm nach jedem Lauf von `flow-idp setup`. Ein
Schalter im Produktcode ist nicht nötig; betroffen ist nur die Einrichtung des
Realms.
