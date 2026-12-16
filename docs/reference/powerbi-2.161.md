# Power BI Desktop 2.161.732.0 assessment

## Exact installer and recipe

On December 17, 2026, the unversioned Microsoft download served **2.161.732.0**
(653,453,112 bytes; HTTP Last-Modified December 14). Its SHA-256 is:

```text
bead7c4e7a3228b919be43c30100dd9d6c58c20ad3518a268d4cfacb4cc2a09c
```

The source CLI registers this exact installer as a **local input** (`setup --installer`).
Automatic setup still selects 2.160.1233.0 until a release pins the new build. The
[machine-readable assessment](powerbi-2.161-assessment.json) records original and patched
hashes. No Microsoft installer or assembly is committed.

## What changed and what was reused

All four recipe files and `PBIDesktop.exe.config` have new hashes. Every existing correction
applies without new patterns:

- The five legacy HTML resources are byte-identical to 2.158. Their common file-offset shift is
  **-1193 bytes**. The scroll bar, dialog serializer and Options show steps apply unchanged.
- The native Options resize: `StartResize` and the relocated
  `FloatingDialogWindow.get_CreateParams` keep the same resolved instructions. Three tokens
  moved (`ReleaseCaptureAndSendButtonDownMessage` 0x060018d0, `get_IsResizable` 0x060018b2, the
  `SettingsDialog` user string 0x70081acc); the method sits at file offset 285628, and the
  getter's MethodDef RVA entry at 103821068 moves from 277167 to 293352. Checked by reading the
  patched assembly back with dnlib.
- Analysis Services: import-table inspection found exactly one `GetCurrentThread` ->
  `ImpersonateAnonymousToken` call pair (file offset 1949572). The existing correction is ported
  with exact input, instruction, import-name and output hashes.
- The sign-in and Auto recovery resources in the Desktop assembly, and
  `WebView2Resources/minerva/reportView.html`, are unchanged.
- The custom-caption `WndProc` and `OnLoad` fingerprints match 2.160, so the window frame patch
  applies as before.
- The Desktop assembly references the same WinRT types and members as 2.160; `WinRTStubs.cs`
  needs no change.

## Validation

`tools/test-powerbi-recipe.py --version 2.161.732.0` passed on files extracted from the exact
installer. A fresh isolated installation (separate XDG directories, runtime 0.1.7-local.18) on
Omarchy completed `setup` with the local installer; `doctor` passed every check. A PBIP opened,
refreshed through the toolbar and rendered both report pages, including the December
rounded and snipped bar corners. This is a bounded check on one host, not release
certification.
