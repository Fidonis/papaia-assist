# S4: Liefern die Kanäle, was der Kanalvertrag verlangt?

**Aufbau.** Testinstanzen in `docker-compose.yml` (Matrix/Conduit, Zulip,
Nextcloud mit Talk), feste Entwicklungswerte, Ports nur auf `127.0.0.1`.
Einmalige Einrichtung:

```bash
C="docker compose -f spikes/s4-channels/docker-compose.yml"
$C up -d
$C exec -T zulip sh -c 'cd /home/zulip/deployments/current && \
  su zulip -c "./manage.py create_realm --string-id= --password=dev-only-user \"S4 Test\" anna@example.test \"Anna Adler\"" && \
  for u in ben assist guest; do su zulip -c "./manage.py create_user -r \"\" --password=dev-only-user $u@example.test $u"; done'
$C exec -T -u www-data nextcloud php occ app:install spreed
for u in anna ben assist guest; do
  $C exec -T -u www-data -e OC_PASS=dev-only-user nextcloud php occ user:add --password-from-env $u
done
```

Matrix-Konten legen `s4.py`, `s5.py` und `s8.py` selbst an (Registrierungstoken).

**Ergebnis.** Matrix, Zulip, Nextcloud Talk erfüllen die Schwelle; Teams nicht
geprüft. Einzelheiten: [`docs/m0/MP-S4.md`](../../docs/m0/MP-S4.md).

**Rückfallstufe.** Nicht gezogen.
