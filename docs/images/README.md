# Images

The pictures the README shows, where they came from and how to make them again.
House rules: [MBanucu/phone-link-proxy#141](https://github.com/MBanucu/phone-link-proxy/issues/141).

| file | alt text | provenance |
|---|---|---|
| `phone-cmd-vs-adb-shell.png` | A terminal: `adb shell whoami` prints `shell`, `adb shell ls /data/data/com.termux/files/home` is `Permission denied`, then `./phone-cmd 'whoami; pwd'` prints `u0_a514` and `/data/data/com.termux/files/home` | Host terminal still of a real run on 2026-11-30 against a Blackview XPLORE 2 (Android 15, DokeOS 4.2), from a checkout at the merge of #4. The serial is a shell variable in the command as shown (`adb -s "$SERIAL"`), so the picture carries no serial; nothing else was painted. 720x192, 7 KB. |

## How the hero was made

The picture is the contrast the code block cannot carry: the same directory is
`Permission denied` to the `shell` uid and readable as `u0_a514` through the
bridge.

```console
$ adb -s "$SERIAL" shell whoami
shell
$ adb -s "$SERIAL" shell ls /data/data/com.termux/files/home
ls: /data/data/com.termux/files/home: Permission denied
$ ./phone-cmd 'whoami; pwd'
u0_a514
/data/data/com.termux/files/home
```

`SERIAL` was the phone's serial; `adb` had two transports attached, so the
command names one. Rendered in a 96-column xterm on a throwaway Xvfb display,
cursor hidden with `tput civis`, mouse excluded with `x11grab -draw_mouse 0`.

## Not pictured

The Install panel (`phone-cmd` for `id -u` and `pwd`) repeats what the hero
already shows. The `allow-external-apps` refusal is part of the RUN_COMMAND
proof tracked as #8 and #9; its phone run is recorded as MP4 and UI events by
[`tests/device.sh`](../device-tier.md), not as a still.
