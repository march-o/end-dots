# Proposed standalone owner .zprofile for one authorized stock login observation.
if [[ $# == 1 && $1 == /usr/bin/start-hyprland && -f /run/user/1000/focus-login-observer/arm ]]; then
    /usr/bin/timeout --foreground --signal=KILL 0.25s \
        /usr/bin/python3 -I -S "$HOME/.local/lib/focus-login-observer/observe.py" \
        "$$" </dev/null >/dev/null 2>&1 || :
fi
