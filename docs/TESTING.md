# M1 — 0.1.0 HTPC checklist

- Install the RPM alongside xStreamLab; verify neither replaces the other.
- Launch from Plasma Bigscreen; verify fullscreen and visible focus.
- Navigate sidebar and Home posters using keyboard and physical remote.
- Hold OK on a poster; Back closes the menu and restores focus.
- Open Search, Library or Settings; Back returns to Home and restores the poster.
- Back on Home shows the exit toast; wait over two seconds and verify it prompts again.
- Press Back twice within two seconds to exit.
- Check the state directory log and test HDMI-CEC where available.
- Playback stop policy is unit-tested; actual playback integration is a later milestone.

# M2 — 0.2.0 HTPC checklist

- Start with a fresh XDG data directory. Verify that the Default profile opens Home.
- In Settings → Profiles, add and rename profiles using the D-pad keyboard. Use Back to cancel an edit.
- Restart with five or more profiles. Verify focus starts at the first avatar, moves between rows, and OK opens Home in the selected profile.
- In Settings → Profiles, switch profiles and verify the Active label follows the selection. Delete the current profile and verify a remaining profile becomes active. Verify the final profile has no Delete action.
- Back up from Settings, then add or rename a profile. Restore, confirm replacement, and verify the original names and profiles reappear. The backup file path is shown in Settings.

# M3 — 0.3.0 HTPC checklist

- In Settings → Addons, verify Cinemeta is enabled and shows its version and movie/series types.
- Install an addon using the URL entry, then install another with Paste. Try an invalid URL and verify the error and Retry are visible.
- Use the remote to move an addon up and down, disable and enable it, and remove it. Restart and verify the order and enabled state persist.
- Switch profiles and verify each has its own addon list. While an addon loads, press Back and verify Settings remains usable.
