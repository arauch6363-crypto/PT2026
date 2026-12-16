#!/usr/bin/env bash
# Lauf auf der VM (beim Hochfahren bzw. vom Timer gestartet): Code aktualisieren, Drive einbinden, taeglich.py.
# Mit PT2026_PAUSEN=1 in ~/.pt2026.env: danach Drive-Uploads abwarten und die Maschine herunterfahren
# (taeglich.py hat dann das Wecken geplant oder der Tag ist fertig). ~/.nicht_abschalten verhindert das (z. B. beim Testen).
# Monatstraining: Start am Monatsersten zwischen 0 und 6 Uhr (Cloud-Scheduler-Job pt2026-training) oder mit der Datei
# ~/.training_jetzt -> erst monatstraining.py (Power, Value, Einlauf neu), dann wie gewohnt herunterfahren; ist es
# danach schon 6:40 oder später, läuft gleich der Tageslauf (der Morgen-Job startet eine laufende Maschine nicht neu).
set -uo pipefail
CODE=$HOME/pt2026
BASE=$HOME/drive/PT_tracking
PY=$HOME/venv/bin/python
TRAINING=0
if [ -e "$HOME/.training_jetzt" ] || { [ "$(date +%d)" = "01" ] && [ "$((10#$(date +%H)))" -lt 6 ]; }; then
  TRAINING=1
fi
git -C "$CODE" pull -q || echo "git pull fehlgeschlagen – laufe mit dem vorhandenen Stand"
einbinden() {
  rclone mount gdrive: "$HOME/drive" --daemon --vfs-cache-mode full --vfs-cache-max-size 20G \
    --vfs-cache-max-age 720h --dir-cache-time 5m --poll-interval 1m --allow-other \
    --rc --rc-addr 127.0.0.1:5572 --rc-no-auth
}
sichtbar() {   # bis zu 60 s warten, bis $BASE in der Einbindung erscheint
  for _ in $(seq 1 12); do [ -d "$BASE" ] && return 0; sleep 5; done
  return 1
}
mountpoint -q "$HOME/drive" || einbinden
# Eine Einbindung kann nach dem Hochfahren bestehen, aber leer sein (alter Rest vom Herunterfahren): dann aushängen,
# übrige rclone-Prozesse beenden und neu einbinden.
if ! sichtbar; then
  echo "Drive eingebunden, aber $BASE fehlt – neu einbinden …"
  fusermount3 -u "$HOME/drive" 2>/dev/null || fusermount -u "$HOME/drive" 2>/dev/null || sudo umount -l "$HOME/drive" 2>/dev/null
  pkill -f "rclone mount gdrive:" 2>/dev/null
  sleep 3
  einbinden
  sichtbar || { echo "Drive nicht eingebunden ($BASE fehlt)"; exit 1; }
fi
# Zwischenspeicher füllen: ~12.000 kleine Parquet-Dateien einzeln aus Drive zu holen dauert sehr lange; parallel
# vorladen (16 gleichzeitig). Liegen sie schon im Cache, ist das in Sekunden durch. Höchstens 45 min.
echo "Drive-Cache vorladen …"
timeout 2700 bash -c 'find "$0/parquet" "$0/modelle" -type f -print0 | xargs -0 -P 16 -n 20 cat > /dev/null' "$BASE" \
  || echo "Vorladen abgebrochen – läuft trotzdem weiter"
[ -f "$HOME/.pt2026.env" ] && set -a && . "$HOME/.pt2026.env" && set +a     # NTFY_TOPIC, DURCHGANG_TOKEN, PT2026_PAUSEN …
uploads_abwarten() {   # $1 = höchstens so viele Minuten auf offene Drive-Uploads warten
  for _ in $(seq 1 $(( $1 * 6 ))); do
    sleep 10
    offen=$(rclone rc vfs/stats --url http://127.0.0.1:5572 2>/dev/null \
      | "$PY" -c "import json,sys; d=json.load(sys.stdin).get('diskCache',{}); print(d.get('uploadsInProgress',0)+d.get('uploadsQueued',0))" 2>/dev/null || echo 0)
    [ "$offen" = "0" ] && break
  done
}
herunterfahren() {
  if [ "${PT2026_PAUSEN:-0}" = "1" ] && [ ! -e "$HOME/.nicht_abschalten" ]; then
    echo "Warte auf Drive-Uploads, dann herunterfahren …"
    uploads_abwarten "$1"
    fusermount3 -u "$HOME/drive" 2>/dev/null || fusermount -u "$HOME/drive" 2>/dev/null || true
    sudo systemctl poweroff
  fi
}
cd "$CODE" || exit 1
if [ "$TRAINING" = "1" ]; then
  rm -f "$HOME/.training_jetzt"
  "$PY" -u monatstraining.py --base "$BASE"
  "$PY" -u monatstraining.py --base "$BASE" --aufraeumen   # falls der Lauf hart beendet wurde (z. B. Speicher voll)
  if [ "$((10#$(date +%H%M)))" -lt 640 ]; then
    herunterfahren 60                                     # Merkmale/Modelle sind groß: bis 60 min Uploads abwarten
    exit 0
  fi
  echo "Monatstraining bis nach 6:40 – Tageslauf direkt anschließen (Uploads laufen nebenher weiter)."
fi
"$PY" -u taeglich.py --base "$BASE"      # -u: Ausgaben sofort im Journal
rc=$?
herunterfahren 10
exit $rc
