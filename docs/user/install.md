# Install Power BI Desktop on Fedora

For the experimental Ubuntu/Debian package, use the [DEB guide](debian-ubuntu.md). For Arch Linux or Omarchy, use the [Arch guide](arch.md).

> [!WARNING]
> **Beta software.** Read [known issues](known-issues.md), keep complete project backups and try copies of your reports first. Microsoft does not support this community installation.

## Before you start

You need **Fedora 44 x86_64**, a **Wayland** desktop session, a working systemd user session and a **Vulkan-capable graphics driver**. Install your GPU's appropriate Vulkan driver before continuing.

Allow approximately **9 GiB for Power BI**, plus its compatibility components, downloads and your reports. Maintenance needs room for downloads, extraction and derived cache, but does not clone the complete installation. Wine can access files available to your user; it is not a sandbox.

## Release availability

**RPM 0.1.0-21 is the current published beta** and enables automatic downloads. `pbi-linux setup` selects Power BI Desktop **2.160.1233.0** and runtime **0.1.8-beta.1**. The [runtime release](https://github.com/cavallaro88/powerbi-linux/releases/tag/runtime-v0.1.8-beta.1) includes corresponding sources and test results. The [Ubuntu/Debian DEB](debian-ubuntu.md) provides the same guided setup.

Earlier published previews (RPM 12–13) need explicit local inputs, and their runtime releases contain source recipes, not compiled packages. Installing such an RPM alone does not install Power BI Desktop.

The manual route remains available: see the [developer installation contract](../reference/installation-lifecycle.md#manual-setup) and [build instructions](../development/build.md). A source-recipe archive cannot be used as a runtime package.

## 1. Install the project tools

Download the binary `.noarch.rpm` from [Releases](https://github.com/cavallaro88/powerbi-linux/releases/tag/v0.1.0-21). The `.src.rpm` is for developers. Open a terminal in the download folder and run, replacing the filename with the package you downloaded:

```bash
sudo dnf install ./powerbi-linux-0.1.0-21.fc44.noarch.rpm
```

DNF installs the Linux dependencies. The project tools install Power BI separately for your user.

## 2. Set up or update your installation

**Already using Power BI Linux?** Close Desktop and back up your reports. After installing the RPM above, run the following commands as your normal user.

```bash
pbi-linux update
pbi-linux doctor
```

Update applies the new runtime and compatibility fixes to your existing Desktop version. If you deliberately want to replace a locally built runtime, use `pbi-linux update --published`. See the [update guide](updates.md).

**First installation?** Run guided setup as your normal user.

```bash
pbi-linux setup
```

It shows the selected versions, asks you to accept the terms, then downloads and verifies the published runtime, Microsoft's Power BI installer, WebView2 and .NET, and installs everything. For unattended use after reviewing the terms, use `pbi-linux setup --accept-license`.

**You do not need to choose a runtime, WebView2 or .NET.** The runtime lets the Windows application run on Linux; WebView2 is Microsoft's embedded browser used by Desktop. Setup selects the tested versions and installs them privately.

### Already downloaded Power BI?

Microsoft's [official Power BI Desktop download page](https://www.microsoft.com/pt-br/download/details.aspx?id=58494) provides **`PBIDesktopSetup_x64.exe`**. To reuse that file with the guided release, run:

```bash
pbi-linux setup --installer '/path/to/PBIDesktopSetup_x64.exe'
```

**Use an installer that matches an exact registered recipe.** The source tree targets **2.160.1233.0** and also accepts **2.160.1151.0**, **2.159.1231.0**, **2.159.883.0** and **2.158.1177.0** as local inputs. Setup checks the installer before provisioning. [Installer and recipe checks](../reference/powerbi-2.160.1233-assessment.json) · [Local input requirements](../reference/installation-lifecycle.md#required-inputs)

## 3. Open your reports

After setup succeeds, open **Power BI Desktop (Wine)** from the application menu. For a report, use the file manager's **Open With** menu, or:

```bash
pbi-linux open
pbi-linux open '/path/to/report.pbix'
pbi-linux doctor
```

PBIX, PBIP and PBIR are supported file types. Default file associations are optional: add `--make-default` during setup if you want to change them. Preferences and credentials persist between launches.

## Recovery and removal

Close all Power BI windows before maintenance. Repeating an interrupted setup with the same inputs resumes completed stages. `pbi-linux repair` and `pbi-linux update` modify the existing prefix in place: no temporary full-prefix copy, retained snapshot or automatic rollback is provided. Back up important files yourself. Failure can leave a partially modified installation requiring repair or reinstallation. Updating the RPM alone does not upgrade Power BI Desktop.

`pbi-linux update` activates the published runtime. To use a local archive instead, pass `--runtime` together with `--runtime-sha256`.

`pbi-linux uninstall` removes desktop integration and preserves managed data. `pbi-linux uninstall --purge` deletes managed installations, caches and settings, including reports saved inside those directories. Remove the RPM separately through DNF.

Start with [troubleshooting](troubleshooting.md) when something fails. See [update policy](updates.md) or the [installation lifecycle](../reference/installation-lifecycle.md) for more detail.
