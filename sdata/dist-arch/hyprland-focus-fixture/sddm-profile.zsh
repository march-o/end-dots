# Source only in the private rehearsal's login profile.
if /usr/bin/python3 /source/sddm_profile.py --admit; then
    export HYPR_OWNER_FIXTURE_SDDM_PATH="$PATH"
    export PATH="$XDG_RUNTIME_DIR/focus-owner/bin:$PATH"
fi
