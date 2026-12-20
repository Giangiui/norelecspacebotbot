#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"
SESSION="norelecbot"
UV_BIN="$(command -v uv || true)"

if [ -z "$UV_BIN" ]; then
  echo "Errore: 'uv' non trovato. Installalo con: curl -LsSf https://astral.sh/uv/install.sh | sh"
  exit 1
fi

if ! command -v tmux >/dev/null 2>&1; then
  echo "Errore: 'tmux' non trovato. Installalo con: sudo apt install tmux"
  exit 1
fi

if [ ! -f .env ] && [[ "$*" != *"-u"* ]]; then
  echo "File .env mancante. Crea .env partendo da .env.example:"
  echo "  cp .env.example .env && nano .env"
  exit 1
fi

"$UV_BIN" sync --quiet

if tmux has-session -t "$SESSION" 2>/dev/null; then
  echo "Sessione tmux '$SESSION' già attiva. Mi riattacco (Ctrl+B poi D per staccarti)..."
  exec tmux attach -t "$SESSION"
fi

ARGS=""
if [ "$#" -gt 0 ]; then
  ARGS=$(printf '%q ' "$@")
fi
CMD="cd $(printf '%q' "$(pwd)") && $(printf '%q' "$UV_BIN") run python -u -m bot.main $ARGS 2>&1 | tee -i -a bot.log; rc=\${PIPESTATUS[0]}; echo; echo \"[Bot terminato con codice \$rc - premi Invio per chiudere]\"; read -r"
tmux new-session -d -s "$SESSION" "bash -lc $(printf '%q' "$CMD")"
echo "Bot avviato nella sessione tmux '$SESSION'."
echo "  - Staccati senza fermarlo: Ctrl+B poi D"
echo "  - Riattaccati in seguito:  tmux attach -t $SESSION"
echo "  - Ferma il bot:           Ctrl+C dentro tmux, di nuovo Ctrl+C per uscire subito (oppure: tmux kill-session -t $SESSION)"
exec tmux attach -t "$SESSION"
