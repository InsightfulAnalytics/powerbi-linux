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

## Proposed correction (not implemented)

Both changes are in `pbi_transport.c` and `device.c`; DXVK already resolves the
host at every `Present`, so its patch is unchanged.

1. Replace the single owner variable with a shared owner registry: each
   receiver adds its process id to a named mapping (like the host registry),
   and `find_cef_panel_host()` accepts the closest ancestor owned by any live
   registered owner.
2. Hit-test inside the host's own toplevel: descend from
   `GetAncestor(host, GA_ROOT)` with `ChildWindowFromPointEx(CWP_SKIPINVISIBLE)`
   instead of starting at `WindowFromPoint`. Hidden sibling proxies, the
   reason for the check, are still rejected; other toplevels, which the
   compositor stacks, are ignored. This also keeps the modal dialog case
   ([Options](options-dialog.md)) and the off-desktop placement of
   [Hyprland](hyprland.md) section 1 working without depending on desktop
   coordinates.

Retest: two Desktops tiled on one output, then on two outputs; a modal dialog
in each; a popup (tooltip, dropdown) over each; and one Desktop alone, as a
regression check.
