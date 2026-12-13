# Two Desktops open at the same time

## Diagnosis: 2026-12-12

Host: Omarchy (Arch based), Hyprland 0.57.2, two outputs. Package 0.1.0-20,
runtime 0.1.7-local.17, Power BI Desktop 2.160.1151.0, WebView2 154.0.4258.62.
Both reports were PBIP projects opened with `pbi-linux open --diagnostics`, the
second while the first was open.

With the second Desktop open, its window showed only the form background
(WhiteSmoke). The first Desktop's window, which had shown its report, went
blank as well, on either output. Both reports had loaded: the diagnostic CDP
port listed a `reportView.html` page for each, both `visible`, and
`Page.captureScreenshot` returned each report fully drawn. Ending the second
Desktop brought the first report back within seconds.

Both Desktops share one WebView2 browser and one GPU process: the second
Desktop's WebView2 environment uses the same user data folder and attaches to
the browser the first one started. Two separate defects in the frame transport
(`runtime/ports/pbi_transport.c` and `dlls/dcomp/device.c` in
`wine-11.18-composition.patch`) follow from that.

### 1. The GPU process publishes only for the first Desktop

`pbi_dcomp_start_consumer()` stores the Desktop's process id in the
`PBI_COMPOSITION_OWNER_PID` environment variable before WebView2 starts. The
browser and GPU processes inherit it. `find_cef_panel_host()`, which DXVK calls
through `pbi_dcomp_resolve_host()` at every `Present`, walks a `Chrome_*`
window's ancestors for the closest one owned by that single process id.

The second Desktop's WebView2 windows have no ancestor owned by the first
Desktop, so the host resolves to `NULL` and `PresentImageGdi()` drops every
frame. The session log shows the second receiver starting
(`pbi-dcomp: receiver started owner=<pid>`) and no `direct publisher` line for
any of its hosts afterwards.

### 2. The first Desktop's host counts as covered

`host_exposed()` paints a host only when one of nine sample points, hit-tested
with `WindowFromPoint`, lands on that host. A Wayland client is never told
where the compositor placed its toplevel, so Wine's desktop coordinates for the
two Desktop windows overlap, and the window Wine stacks above (the
newer one) wins the samples. Hyprland showed the two side by side on one
output, and Wine's hit test still found the second Desktop's window over the
first. The exact coordinates were not recorded.

With `PBI_COMPOSITION_DIAG`, the first Desktop's receiver logged a delivered
frame every two seconds (the diagnostic rate) before the second Desktop opened.
Once it opened, one delivery logged a foreign window at the centre
(`center-hit=<second window> owner-host=0`), and then no frame was delivered for
about two minutes. Nine deliveries followed within twenty seconds of ending the
second Desktop.

## Correction

Runtime 0.1.7-local.18 changes both, in `runtime/ports/pbi_transport.c` and
`find_cef_panel_host()` in the composition patch. DXVK already resolves the
host at every `Present`, so its patch is unchanged.

1. Every receiver lists its process id in a shared owner list (the named
   mapping `__pbi_dcomp_v3_owners`, under the host registry's lock), and
   `find_cef_panel_host()` takes the closest ancestor owned by any listed
   Desktop. The environment variable is gone. Each receiver drops the ids of
   Desktops that have exited when it starts and once a second, so a process
   that later gets one of those ids is not taken for a Desktop.
2. `host_exposed()` hit-tests inside the host's own top-level window: it
   descends from `GetAncestor(host, GA_ROOT)` with
   `ChildWindowFromPointEx(CWP_SKIPINVISIBLE)` and no longer starts at
   `WindowFromPoint`. Hidden sibling proxies, the reason for the check, are
   still never painted. Other top-level windows, which the compositor stacks
   as separate surfaces, no longer count as covering a host: this covers the
   other Desktop's window, and also a dialog over part of the host (see
   [Options](options-dialog.md)), where painting under the dialog hides
   nothing.

### Evidence

| Check | 0.1.7-local.17 | Corrected |
|---|---|---|
| `tools/test-two-desktops.py` (own prefix, three processes, disposable windows) | 1 passed, 3 failed: the second host never resolved, and neither host showed its frame | 4 passed |
| Two QA Desktops (fixture and a copy) under a headless compositor, `--diagnostics` | No `direct publisher` line for the second Desktop; its window showed only the form background. The first Desktop delivered once after the second opened, then nothing | Both Desktops delivered for 90 seconds, and both windows' captures showed Desktop's full UI |
| First Desktop ended with the second still open | | The second kept delivering (one diagnostic line every two seconds for a minute) |
| `tools/test-modal-frames.py` | 3 passed | 3 passed |
| Second report opened with File > Open, both Desktops tiled side by side on Hyprland (production host) | | Both windows drew their reports |

The two Desktop rows ran on a QA install (runtime 0.1.7-local.15 with only
`dcomp.dll` replaced by the corrected build) under a headless Weston at
2560 x 1440. As on Hyprland, Wine's coordinates for the two windows overlapped. The two test rows ran on the full local.18 build.
