# SPDX-License-Identifier: GPL-3.0-or-later
import io
import json
import os
from pathlib import Path
import shutil
import shlex
import subprocess
import tarfile
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'src'))
from pbi_linux import assets, common, coordination, launch, patches, provision, pe_cache, desktop, webview, cli
from pbi_linux.wine import Prefix, maintenance_env
from pbi_linux.installation import Installation


class ProductTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.env = patch.dict(os.environ, {name:str(self.root/name) for name in
                    ('XDG_DATA_HOME','XDG_CONFIG_HOME','XDG_CACHE_HOME','XDG_STATE_HOME','XDG_RUNTIME_DIR')})
        self.env.start()
        self.paths = common.Paths()
        self.paths.create()

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_xdg_isolation_and_private_metadata(self):
        common.atomic_json(self.paths.active, {'sample':'value'})
        self.assertTrue(self.paths.active.is_relative_to(self.root))
        self.assertEqual(self.paths.active.stat().st_mode & 0o777, 0o600)
        self.assertEqual(common.read_json(self.paths.active), {'sample':'value'})

    def test_incomplete_maintenance_blocks_launch_before_starting_a_service(self):
        runtime=self.runtime()
        prefix=self.paths.data/'profiles/fixture';prefix.mkdir(parents=True)
        common.atomic_json(self.paths.active,{'prefix':str(prefix),'runtime':str(runtime),'patches':{},'runtime_sha256':'a'*64})
        common.atomic_json(self.paths.state/'maintenance.json',{'status':'running'})
        with patch.object(launch,'busy',return_value=False), patch.object(launch,'run') as run:
            with self.assertRaisesRegex(common.Error,'maintenance'):
                launch.open_file(self.paths,None)
        run.assert_not_called()

    def test_doctor_reports_incomplete_maintenance(self):
        common.atomic_json(self.paths.state/'maintenance.json',{'status':'failed'})
        with patch.object(cli.subprocess,'run',return_value=SimpleNamespace(returncode=0)):
            result=cli.doctor(self.paths)
        checks=[c for c in result['checks'] if c['name']=='maintenance']
        self.assertEqual(len(checks),1)
        self.assertFalse(checks[0]['ok'])

    def test_wine_installer_reboot_status_requires_explicit_opt_in(self):
        result=subprocess.CompletedProcess(['wine','installer.exe'],194,stdout='',stderr='')
        with patch.object(common.subprocess,'run',return_value=result):
            with self.assertRaises(common.Error):common.run(['ordinary-command'])
            common.run(['wine','installer.exe'],success_codes=(0,194))

    def test_lock_serializes_open_and_maintenance(self):
        with self.paths.lock('maintenance'):
            with self.assertRaises(common.Error):
                with self.paths.lock('maintenance'):
                    self.fail('Acquired an already held maintenance lock')

    def test_lock_waits_a_bounded_time_for_its_holder(self):
        import threading
        held, release = threading.Event(), threading.Event()
        def holder():
            with self.paths.lock('launch'):
                held.set()
                release.wait(5)
        thread = threading.Thread(target=holder)
        thread.start()
        try:
            self.assertTrue(held.wait(5))
            with self.assertRaisesRegex(common.Error, 'launch'):
                with self.paths.lock('launch', wait=.2):
                    self.fail('Acquired a held lock')
            threading.Timer(.2, release.set).start()
            with self.paths.lock('launch', wait=5):
                pass
            # A different lock is independent of it.
            with self.paths.lock('maintenance'):
                pass
        finally:
            release.set()
            thread.join()

    def test_second_open_waits_for_the_first_but_maintenance_still_refuses_it(self):
        # Two reports opened together: the second must not be told that
        # maintenance is running while the first is only starting the session.
        import threading
        runtime=self.runtime()
        prefix=self.paths.data/'profiles/fixture';prefix.mkdir(parents=True)
        common.atomic_json(self.paths.active,{'prefix':str(prefix),'runtime':str(runtime),'patches':{},'runtime_sha256':'a'*64})
        self.paths.socket.touch()
        entered, release, order = threading.Event(), threading.Event(), []
        def request(paths, filename, diagnostics):
            order.append('start')
            entered.set()
            if len(order) == 1:
                release.wait(5)
            order.append('end')
            return {'ok': True}
        with patch.object(launch,'request',side_effect=request), patch('pbi_linux.desktop.refresh_icon'):
            first = threading.Thread(target=launch.open_file, args=(self.paths, None))
            first.start()
            self.assertTrue(entered.wait(5))
            threading.Timer(.3, release.set).start()
            launch.open_file(self.paths, None)
            first.join()
            self.assertEqual(order, ['start', 'end', 'start', 'end'])
            with self.paths.lock('maintenance'):
                with self.assertRaisesRegex(common.Error, 'maintenance'):
                    launch.open_file(self.paths, None)
            with self.paths.lock('launch'), patch.object(coordination, 'LAUNCH_WAIT', .1):
                with self.assertRaisesRegex(common.Error, 'launch'):
                    launch.open_file(self.paths, None)

    def test_desktop_started_by_desktop_counts_as_a_running_desktop(self):
        prefix = self.paths.data/'profiles/fixture'
        processes = self.root/'proc'
        def process(pid, arguments, wineprefix=prefix, environ=True):
            folder = processes/str(pid)
            folder.mkdir(parents=True)
            (folder/'cmdline').write_bytes(b'\0'.join(a.encode() for a in arguments) + b'\0' * 40)
            if environ:
                (folder/'environ').write_bytes(b'HOME=/home/user\0WINEPREFIX=' + str(wineprefix).encode() + b'\0')
        (processes/'self').mkdir(parents=True)
        process(10, ['C:\\windows\\system32\\services.exe'])
        process(11, ['Z:\\tmp\\NotPBIDesktop.exe', 'PBIDesktop.exe.config'])
        process(12, ['C:\\Program Files\\Microsoft Power BI Desktop\\bin\\PBIDesktop.exe',
                     'Z:\\tmp\\Report.pbip'], wineprefix=str(prefix) + '-other')
        process(13, ['PBIDesktop.exe'], environ=False)  # Exited between the two reads.
        process(14, [])  # A zombie has no command line.
        self.assertFalse(launch.desktop_running(prefix, processes))
        # The form Wine shows for a Desktop that Desktop started itself.
        process(20, ['C:\\Program Files\\Microsoft Power BI Desktop\\bin\\PBIDesktop.exe',
                     'Z:\\tmp\\Report.pbip'])
        self.assertTrue(launch.desktop_running(prefix, processes))
        shutil.rmtree(processes/'20')
        # The broker's own start: wine PBIDesktop.exe, before and after Wine renames it.
        process(21, ['/opt/runtime/bin/wine', 'PBIDesktop.exe', 'Z:\\tmp\\Report.pbip'])
        self.assertTrue(launch.desktop_running(prefix, processes))
        shutil.rmtree(processes/'21')
        process(22, ['pbidesktop.EXE', 'Z:\\tmp\\Report.pbip'])
        self.assertTrue(launch.desktop_running(prefix, processes))

    def test_desktop_open_means_a_desktop_in_any_managed_profile(self):
        processes = self.root/'proc'
        def process(pid, wineprefix):
            folder = processes/str(pid)
            folder.mkdir(parents=True)
            (folder/'cmdline').write_bytes(b'C:\\Program Files\\Microsoft Power BI Desktop\\bin\\PBIDesktop.exe\0')
            (folder/'environ').write_bytes(b'WINEPREFIX=' + str(wineprefix).encode() + b'\0')
        processes.mkdir()
        self.assertFalse(common.desktop_open(self.paths, processes))
        process(10, self.root/'elsewhere/profiles/fixture')
        process(11, str(self.paths.data/'profiles'))  # The folder itself is no prefix.
        process(12, str(self.paths.data/'profiles-old/fixture'))
        self.assertFalse(common.desktop_open(self.paths, processes))
        process(13, self.paths.data/'profiles/another')
        self.assertTrue(common.desktop_open(self.paths, processes))

    def test_source_export_excludes_model_cache_credentials_and_binaries(self):
        project=self.root/'standalone'
        actual=Path(__file__).resolve().parents[2]
        for name in ('src','runtime','connectors','tests','packaging','tools','docs','.github','LICENSES'):
            (project/name).mkdir(parents=True)
        for name in ('LICENSE','README.md','CONTRIBUTING.md','SECURITY.md','SECURITY-RULES.md','CODE_OF_CONDUCT.md','CHANGELOG.md','.gitignore'):
            (project/name).write_text('public')
        for name in ('export-source.py','source_tree.py'):
            shutil.copy2(actual/'tools'/name,project/'tools'/name)
        # What a finished makepkg run leaves beside the PKGBUILD.
        arch=project/'packaging/arch'
        (arch/'pkg/usr/share/licenses').mkdir(parents=True)
        (arch/'pkg/usr/share/licenses/LICENSE').symlink_to('/usr/share/powerbi-linux/LICENSE')
        (arch/'src').mkdir()
        (arch/'src/tracked-files').write_text('private test sentinel')
        (arch/'powerbi-linux-0.1.0-19-x86_64.pkg.tar.zst').write_text('private test sentinel')
        (arch/'PKGBUILD').write_text('public recipe')
        fixture=project/'tests/synthetic'
        (fixture/'.pbi').mkdir(parents=True)
        for name in ('.pbi/cache.abf','.env','.env.local','customer.pbix','Customer.PBIX','key.snk','built.dll'):
            (fixture/name).write_text('private test sentinel')
        (fixture/'definition.pbir').write_text('public synthetic definition')
        export=self.root/'public-export'
        subprocess.run([sys.executable,project/'tools/export-source.py',export],check=True,capture_output=True)
        files=[p for p in export.rglob('*') if p.is_file()]
        self.assertFalse(any('private test sentinel' in p.read_text() for p in files))
        self.assertTrue((export/'tests/synthetic/definition.pbir').is_file())
        self.assertEqual([p.name for p in (export/'packaging/arch').iterdir()],['PKGBUILD'])
        # A symlink in an exported directory could copy private host files.
        (project/'docs/host').symlink_to('/etc')
        linked=subprocess.run([sys.executable,project/'tools/export-source.py',self.root/'linked-export'],
                              capture_output=True,text=True)
        self.assertNotEqual(linked.returncode,0)
        self.assertIn('docs/host',linked.stderr)
        self.assertFalse((self.root/'linked-export').exists())
        (project/'docs/host').unlink()
        # A destination inside an exported directory would recursively copy
        # itself, potentially filling the user's disk before packaging.
        nested=project/'tests/nested-export'
        rejected=subprocess.run([sys.executable,project/'tools/export-source.py',nested],capture_output=True)
        self.assertNotEqual(rejected.returncode,0)
        self.assertFalse(nested.exists())

    def test_paths_are_passed_as_single_arguments(self):
        source = self.root/'relatório $(touch nope) ; spaced.PBIX'
        source.touch()
        self.assertEqual(launch.file_argument(str(source)), str(source))
        with self.assertRaises(common.Error):
            launch.file_argument(str(self.root/'missing.pbip'))
        with self.assertRaises(common.Error):
            launch.file_argument(str(self.root/'not-a-project.exe'))

    def test_all_supported_file_extensions(self):
        for extension in ('.pbix','.pbip','.pbir'):
            file = self.root/('file'+extension)
            file.touch()
            self.assertEqual(launch.file_argument(str(file)),str(file))

    def tar_entry(self, name, *, link=None):
        archive = self.root/'runtime.tar'
        with tarfile.open(archive, 'w') as tar:
            member = tarfile.TarInfo(name)
            if link:
                member.type = tarfile.SYMTYPE
                member.linkname = link
                tar.addfile(member)
            else:
                member.size = 1
                tar.addfile(member, io.BytesIO(b'x'))
        return archive

    def test_archive_rejects_traversal(self):
        # '../escape' extracted into root/extract0 would land at root/escape.
        absolute = self.root/'absolute-escape'
        for index, name in enumerate(('../escape', str(absolute))):
            archive = self.tar_entry(name)
            with self.assertRaises(common.Error):
                assets.extract_runtime(archive,self.root/('extract'+str(index)))
        self.assertFalse((self.root/'escape').exists())
        self.assertFalse(absolute.exists())

    def test_archive_rejects_symlink_escape(self):
        archive = self.tar_entry('link', link='../../outside')
        with self.assertRaises(common.Error):
            assets.extract_runtime(archive,self.root/'extracted')

    def runtime(self):
        runtime=self.paths.data/'runtimes/test'
        files={}
        for name in ('bin/wine','bin/wineserver','bin/winepath','helpers/PowerBICompositionManager.dll'):
            file=runtime/name
            file.parent.mkdir(parents=True,exist_ok=True)
            file.write_bytes(b'test')
            files[name]=common.digest(file)
        common.atomic_json(runtime/'runtime.json',{'schema':1,'arch':'x86_64','files':files})
        return runtime

    def test_runtime_verification_detects_tampering(self):
        runtime=self.runtime()
        assets.verify_runtime(runtime)
        (runtime/'bin/wine').write_text('tampered')
        with self.assertRaises(common.Error):
            assets.verify_runtime(runtime)

    def test_failed_update_does_not_activate_or_replace_previous(self):
        runtime=self.runtime()
        prefix=self.paths.data/'profiles/current'
        prefix.mkdir(parents=True)
        initial={'schema':1,'prefix':str(prefix),'runtime':str(runtime),'patches':{},'runtime_sha256':'a'*64}
        common.atomic_json(self.paths.active,initial)
        class Args:
            command='update'
            runtime='/missing'
            runtime_sha256='f'*64
        with patch.object(coordination,'busy',return_value=False), patch.object(provision,'install_runtime',side_effect=common.Error('bad runtime')):
            with self.assertRaises(common.Error):
                provision.maintain(self.paths,Args())
        self.assertEqual(common.read_json(self.paths.active),initial)
        self.assertFalse(self.paths.previous.exists())

    def test_repair_reuses_the_active_prefix_without_snapshot_or_retention(self):
        runtime=self.runtime()
        prefix=self.paths.data/'profiles/snapshot-active-fixture'
        prefix.mkdir(parents=True)
        report=prefix/'synthetic.pbix';report.write_bytes(b'preserve synthetic report')
        legacy=self.paths.data/'profiles/legacy-snapshot'
        legacy.mkdir();(legacy/'sentinel').write_text('do not delete existing data')
        initial={'schema':1,'prefix':str(prefix),'runtime':str(runtime),'patches':{},
                 'runtime_sha256':'a'*64,'powerbi_version':'2.159.883.0'}
        common.atomic_json(self.paths.active,initial)
        common.atomic_json(self.paths.previous,{**initial,'prefix':str(legacy)})
        before=set((self.paths.data/'profiles').iterdir())
        with patch.object(coordination,'busy',return_value=False), patch.object(provision,'run') as run, \
             patch.object(provision,'configure',return_value={'new.dll':'b'*64}) as configure, \
             patch.object(Prefix,'stop_server'), patch.object(pe_cache,'prepare'), \
             patch.object(provision,'verified_webview',return_value=self.root/'msedge.dll'), \
             patch.object(desktop,'integrate'):
            provision.maintain(self.paths,SimpleNamespace(command='repair'))
        self.assertEqual(configure.call_args.args[0].prefix,prefix)
        self.assertEqual(set((self.paths.data/'profiles').iterdir()),before)
        self.assertEqual(common.read_json(self.paths.active)['prefix'],str(prefix))
        self.assertFalse(self.paths.previous.exists())
        self.assertEqual(report.read_bytes(),b'preserve synthetic report')
        self.assertEqual((legacy/'sentinel').read_text(),'do not delete existing data')
        self.assertFalse(any(str(call.args[0][0])=='cp' for call in run.call_args_list))

    def test_failed_in_place_update_is_marked_and_can_be_retried_without_copy(self):
        runtime=self.runtime()
        newer=self.paths.data/'runtimes/newer'
        shutil.copytree(runtime,newer)
        prefix=self.paths.data/'profiles/existing'
        prefix.mkdir(parents=True)
        report=prefix/'synthetic.pbix';report.write_text('preserve')
        initial={'schema':1,'prefix':str(prefix),'runtime':str(runtime),'patches':{},
                 'runtime_sha256':'a'*64,'powerbi_version':'2.159.883.0'}
        common.atomic_json(self.paths.active,initial)
        marker=self.paths.state/'maintenance.json'
        args=SimpleNamespace(command='update',runtime='synthetic-archive',runtime_sha256='b'*64)
        def interrupted(target, *unused):
            (target.prefix/'partial-change').write_text('in-place change')
            raise common.Error('Synthetic configure failure')
        with patch.object(coordination,'busy',return_value=False), patch.object(provision,'run'), \
             patch.object(provision,'install_runtime',return_value=newer), \
             patch.object(Prefix,'stop_server'), patch.object(pe_cache,'prepare'), \
             patch.object(provision,'verified_webview',return_value=self.root/'msedge.dll'), \
             patch.object(desktop,'integrate'), patch.object(provision,'configure',side_effect=interrupted):
            with self.assertRaises(common.Error):
                provision.maintain(self.paths,args)
        self.assertTrue(marker.is_file(), 'Interrupted in-place maintenance must be recorded')
        self.assertEqual(common.read_json(marker)['status'],'failed')
        self.assertEqual(common.read_json(self.paths.active),initial)
        self.assertTrue((prefix/'partial-change').is_file())
        self.assertEqual(list((self.paths.data/'profiles').iterdir()),[prefix])
        with patch.object(coordination,'busy',return_value=False), patch.object(provision,'run'), \
             patch.object(provision,'install_runtime',return_value=newer), \
             patch.object(Prefix,'stop_server'), patch.object(pe_cache,'prepare'), \
             patch.object(provision,'verified_webview',return_value=self.root/'msedge.dll'), \
             patch.object(desktop,'integrate'), patch.object(provision,'configure',return_value={}):
            provision.maintain(self.paths,args)
        self.assertFalse(marker.exists())
        self.assertEqual(common.read_json(self.paths.active)['runtime'],str(newer))
        self.assertEqual(common.read_json(self.paths.active)['prefix'],str(prefix))
        self.assertFalse(self.paths.previous.exists())
        self.assertEqual(report.read_text(),'preserve')

    def test_interrupted_maintenance_warns_before_mutation_and_records_failure(self):
        runtime=self.runtime()
        prefix=self.paths.data/'profiles/fixture';prefix.mkdir(parents=True)
        initial={'prefix':str(prefix),'runtime':str(runtime),'patches':{},'runtime_sha256':'a'*64}
        common.atomic_json(self.paths.active,initial)
        with patch.object(coordination,'busy',return_value=False), patch('builtins.print') as output, \
             patch.object(Prefix,'stop_server') as stopped:
            def interrupt(command, **kwargs):
                self.assertIn('in place',output.call_args.args[0])
                self.assertIn('no snapshot or automatic rollback',output.call_args.args[0])
                self.assertTrue(output.call_args.kwargs['flush'])
                raise KeyboardInterrupt()
            with patch.object(provision,'run',side_effect=interrupt):
                with self.assertRaises(KeyboardInterrupt):
                    provision.maintain(self.paths,SimpleNamespace(command='repair'))
        stopped.assert_called_once()
        self.assertEqual(common.read_json(self.paths.maintenance)['status'],'failed')
        self.assertEqual(common.read_json(self.paths.active),initial)

    def test_interrupted_setup_resumes_completed_stages_before_activation(self):
        # A successful reinstall must also clear stale maintenance state.
        common.atomic_json(self.paths.maintenance,{'status':'failed'})
        source=self.root/'installer.exe'
        source.write_bytes(b'synthetic installer')
        runtime=self.runtime()
        args=SimpleNamespace(accept_license=True,installer=str(source),runtime='/unused',
            runtime_sha256='a'*64,webview_runtime=str(source),
            dotnet_installer=str(source),dotnet40_installer=str(source),make_default=False)
        commands=[]
        interrupted=True
        def stage(command, **kwargs):
            if 'env' in kwargs:
                self.assertIn('winemenubuilder.exe=d',kwargs['env']['WINEDLLOVERRIDES'])
            commands.append([str(x) for x in command])
            if any(commands[-1][1].endswith('/' + name) for name in ('dotnet40.exe', 'dotnet48.exe', 'powerbi.exe')):
                self.assertIn('may take several minutes without output', output.call_args.args[0])
                self.assertTrue(output.call_args.kwargs.get('flush'))
            if 'wineboot.exe' in commands[-1]:
                self.assertTrue((Path(kwargs['env']['WINEPREFIX'])/'drive_c/powerbi-linux-inputs').is_dir())
            if interrupted and commands[-1][1].endswith('/dotnet40.exe'):
                raise common.Error('Simulated interrupted installer')
        edge=self.root/'154.0.4258.53/msedge.dll'
        with patch.object(coordination,'busy',return_value=False), patch.object(provision,'check_digest'), \
             patch.object(provision,'webview_config',return_value=provision.webview_config()), \
             patch.object(assets,'download',return_value=source), patch.object(assets,'cache_copy'), \
             patch.object(provision,'install_runtime',return_value=runtime), \
             patch.object(provision,'run',side_effect=stage), patch.object(Prefix,'stop_server'), \
             patch.object(provision,'configure',return_value={}), \
             patch.object(provision,'verified_webview',return_value=edge), patch.object(pe_cache,'prepare'), \
             patch.object(desktop,'integrate') as integration, patch('builtins.print') as output:
            with self.assertRaises(common.Error):
                provision.setup(self.paths,args)
            self.assertFalse(self.paths.active.exists())
            self.assertFalse(self.paths.previous.exists())
            integration.assert_not_called()
            interrupted=False
            provision.setup(self.paths,args)
            integration.assert_called_once()
        self.assertEqual(sum('wineboot.exe' in c for c in commands),1)
        self.assertTrue(self.paths.active.exists())
        self.assertFalse(self.paths.maintenance.exists())

    def test_uninstall_clears_only_our_empty_previous_association(self):
        # GIO can auto-select a newly registered sole handler before an explicit
        # default was saved. Uninstall must also clear our token in that case.
        common.atomic_json(self.paths.config/'desktop.json', {'defaults':{}})
        file=self.paths.config.parent/'mimeapps.list'
        file.write_text('[Default Applications]\n'+desktop.MIMES[0]+'='+desktop.DESKTOP_ID+';\n'
                        'application/pdf=reader.desktop;\n[Added Associations]\ntext/plain=editor.desktop;\n')
        response=SimpleNamespace(stdout=desktop.DESKTOP_ID+'\n',returncode=0)
        with patch.object(desktop.shutil,'which',return_value='/usr/bin/tool'), \
             patch.object(desktop.subprocess,'run',return_value=response):
            desktop.remove(self.paths)
        content=file.read_text()
        self.assertNotIn(desktop.MIMES[0],content)
        self.assertIn('reader.desktop;',content)
        self.assertIn('editor.desktop;',content)

    def test_legacy_rollback_is_rejected_without_changing_existing_profiles(self):
        runtime=self.runtime()
        first=self.paths.data/'profiles/first'
        second=self.paths.data/'profiles/second'
        first.mkdir(parents=True)
        second.mkdir(parents=True)
        one={'prefix':str(first),'runtime':str(runtime),'patches':{},'runtime_sha256':'a'*64}
        two={**one,'prefix':str(second)}
        common.atomic_json(self.paths.active,two)
        common.atomic_json(self.paths.previous,one)
        with patch.object(coordination,'busy',return_value=False):
            with self.assertRaisesRegex(common.Error,'no longer'):
                provision.rollback(self.paths)
        self.assertEqual(common.read_json(self.paths.active),two)
        self.assertEqual(common.read_json(self.paths.previous),one)
        self.assertTrue(first.is_dir())
        self.assertTrue(second.is_dir())

    def test_legacy_wine_cleanup_preserves_foreign_prefixes_and_shared_mime(self):
        apps=self.paths.data.parent/'applications';apps.mkdir(parents=True)
        mimes=self.paths.data.parent/'mime/packages';mimes.mkdir(parents=True)
        owned=self.paths.data/'profiles'/'snapshot-retired'
        foreign=self.root/'other-wine-prefix'
        def entry(name,prefix,mime):
            file=apps/name
            file.write_text('[Desktop Entry]\nType=Application\nName=Fixture\nMimeType='+mime+';\nExec=env '+shlex.quote('WINEPREFIX='+str(prefix))+' wine start %f\n')
            return file
        removed=entry('wine-extension-pbix.desktop',owned,'application/x-wine-extension-pbix')
        preserved=entry('wine-extension-reg.desktop',foreign,'application/x-wine-extension-reg')
        shared=entry('wine-extension-xaml.desktop',owned,'application/x-wine-extension-xaml')
        reader=entry('other-reader.desktop',foreign,'application/x-wine-extension-xaml')
        for name in ('pbix','reg','xaml'):(mimes/('x-wine-extension-'+name+'.xml')).write_text('MIME fixture')
        with patch.dict(os.environ,{'XDG_DATA_DIRS':str(self.root/'system')}):
            desktop.remove_legacy_wine_entries(self.paths)
        self.assertFalse(removed.exists());self.assertFalse(shared.exists())
        self.assertTrue(preserved.exists());self.assertTrue(reader.exists())
        self.assertFalse((mimes/'x-wine-extension-pbix.xml').exists())
        self.assertTrue((mimes/'x-wine-extension-reg.xml').exists())
        self.assertTrue((mimes/'x-wine-extension-xaml.xml').exists())

    def test_user_uninstall_masks_the_rpm_entry_and_repair_restores_it(self):
        system=self.root/'system-share'
        entry=system/'applications'/desktop.DESKTOP_ID
        entry.parent.mkdir(parents=True)
        entry.write_text('[Desktop Entry]\nName=System entry sentinel\nType=Application\nExec=true\n')
        original=entry.read_bytes()
        with patch.dict(os.environ,{'XDG_DATA_DIRS':str(system)}), patch.object(desktop.shutil,'which',return_value=None):
            desktop.remove(self.paths)
            user=self.paths.data.parent/'applications'/desktop.DESKTOP_ID
            self.assertIn('Hidden = true',user.read_text())
            self.assertEqual(entry.read_bytes(),original)
            desktop.integrate(self.paths)
            self.assertNotIn('Hidden',user.read_text())
            self.assertEqual(entry.read_bytes(),original)

    def test_invalid_rollback_preserves_active(self):
        common.atomic_json(self.paths.active,{'sentinel':True})
        common.atomic_json(self.paths.previous,{'prefix':'/outside','runtime':'/outside','patches':{}})
        with patch.object(coordination,'busy',return_value=False):
            with self.assertRaises(common.Error):
                provision.rollback(self.paths)
        self.assertEqual(common.read_json(self.paths.active),{'sentinel':True})

    def test_cache_identity_changes_with_source_identity(self):
        file=self.root/'edge.dll'
        file.write_text('source')
        before=pe_cache.identity(file.stat(),123,456)
        replacement=self.root/'new.dll'
        replacement.write_text('source')
        replacement.replace(file)
        self.assertNotEqual(pe_cache.identity(file.stat(),123,456),before)

    def test_release_env_disables_diagnostic_inheritance(self):
        runtime=self.runtime()
        prefix=self.paths.data/'profiles/test'
        prefix.mkdir(parents=True)
        install=Installation(prefix,runtime,{},'a'*64,self.paths.cache)
        with patch.dict(os.environ, {'PBI_UI_DIAGNOSTICS':'1','PBI_WAYLAND_CAPTURE_DIR':'/tmp/secret',
                 'WINELOADER':'/old/wine','WINESERVER':'/old/wineserver','WINEARCH':'win32',
                 'WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS':'--remote-debugging-port=9229'}), \
             patch.object(launch,'verified_webview',return_value=prefix/'edge.dll'), patch.object(pe_cache,'refresh',return_value=False):
            env=launch.environment(self.paths,install)
            setup_env=maintenance_env(prefix)
        self.assertNotIn('PBI_UI_DIAGNOSTICS',env)
        self.assertNotIn('PBI_WAYLAND_CAPTURE_DIR',env)
        self.assertNotIn('remote-debugging',env['WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS'])
        self.assertEqual(env['APPDOMAIN_MANAGER_TYPE'],'CompositionManager')
        self.assertIn('winemenubuilder.exe=d',env['WINEDLLOVERRIDES'])
        self.assertIn('winemenubuilder.exe=d',setup_env['WINEDLLOVERRIDES'])
        self.assertNotIn('DISPLAY',env)
        for key in ('WINELOADER','WINESERVER','WINEARCH','PBI_UI_DIAGNOSTICS','PBI_WAYLAND_CAPTURE_DIR'):
            self.assertNotIn(key,env)
            self.assertNotIn(key,setup_env)

    def test_configured_manager_is_not_inherited_by_other_programs(self):
        runtime=self.runtime()
        prefix=self.paths.data/'profiles/test'
        prefix.mkdir(parents=True)
        config=prefix/provision.BIN/patches.DESKTOP_CONFIG
        config.parent.mkdir(parents=True)
        config.write_bytes(b'<configuration />')
        install=Installation(prefix,runtime,{patches.DESKTOP_CONFIG:common.digest(config)},'a'*64,self.paths.cache)
        with patch.dict(os.environ,{'APPDOMAIN_MANAGER_ASM':'Other','APPDOMAIN_MANAGER_TYPE':'Other'}), \
             patch.object(launch,'verified_webview',return_value=prefix/'edge.dll'), patch.object(pe_cache,'refresh',return_value=False):
            env=launch.environment(self.paths,install)
        self.assertNotIn('APPDOMAIN_MANAGER_ASM',env)
        self.assertNotIn('APPDOMAIN_MANAGER_TYPE',env)
        self.assertEqual(env['PBI_CULTURE_WORKAROUND'],'1')

    def test_unvalidated_webview_is_rejected_before_launch(self):
        prefix=self.paths.data/'profiles/test'
        source=prefix/'drive_c/Program Files (x86)/Microsoft/EdgeWebView/Application/155.0.0.0/msedge.dll'
        source.parent.mkdir(parents=True)
        source.write_bytes(b'unknown updated version')
        with self.assertRaisesRegex(common.Error,'Fixed WebView2 runtime is not provisioned'):
            provision.verified_webview(prefix)

    def fixed_config(self):
        dll=self.root/'dll';dll.write_bytes(b'synthetic browser DLL')
        exe=self.root/'exe';exe.write_bytes(b'synthetic browser EXE')
        return {'distribution':'fixed','runtime_version':'154.0.4258.62',
                'runtime_dll_sha256':common.digest(dll),'runtime_exe_sha256':common.digest(exe),
                'cab_root':'Microsoft.FixedRuntime','sha256':common.digest(dll)},dll,exe

    def test_fixed_webview_is_independent_of_evergreen_updates(self):
        config,dll,exe=self.fixed_config()
        prefix=self.paths.data/'profiles/fixed'
        fixed=webview.folder(prefix,config);fixed.mkdir(parents=True)
        shutil.copy2(dll,fixed/'msedge.dll');shutil.copy2(exe,fixed/'msedgewebview2.exe')
        evergreen=prefix/'drive_c/Program Files (x86)/Microsoft/EdgeWebView/Application/155.0.0.0'
        evergreen.mkdir(parents=True);(evergreen/'msedge.dll').write_bytes(b'unknown automatic update')
        with patch.object(provision,'webview_config',return_value=config):
            self.assertEqual(provision.verified_webview(prefix),fixed/'msedge.dll')
            (fixed/'msedge.dll').write_bytes(b'tampered')
            with self.assertRaises(common.Error):provision.verified_webview(prefix)

    def test_failed_fixed_webview_extraction_preserves_the_profile(self):
        config,dll,exe=self.fixed_config()
        prefix=self.paths.data/'profiles/fixed'
        target=webview.folder(prefix,config);target.mkdir(parents=True)
        (target/'msedge.dll').write_bytes(b'old transaction copy')
        with patch.object(webview.shutil,'which',return_value='/usr/bin/cabextract'), \
             patch.object(webview,'run',side_effect=common.Error('interrupted extraction')):
            with self.assertRaises(common.Error):webview.install(prefix,dll,config,self.root/'extract.log')
        self.assertEqual((target/'msedge.dll').read_bytes(),b'old transaction copy')
        self.assertFalse(list(target.parent.glob('.extract-*')))

    def test_broker_starts_in_service_with_explicit_module_path(self):
        runtime=self.runtime()
        prefix=self.paths.data/'profiles/test'
        prefix.mkdir(parents=True)
        common.atomic_json(self.paths.active,{'prefix':str(prefix),'runtime':str(runtime),'patches':{},'runtime_sha256':'a'*64})
        commands=[]
        def run(cmd, **kwargs):
            commands.append(cmd)
            self.paths.socket.touch()
            return ''
        # The host checks are host.py's (test_host); this test is about the service command.
        with patch.dict(os.environ,{'XDG_CURRENT_DESKTOP':'GNOME'}), patch.object(launch.host,'require') as required, \
             patch.object(launch,'run',side_effect=run), patch.object(launch,'request',return_value={'ok':True}):
            launch.open_file(self.paths,None)
        required.assert_called_once_with()
        cmd=commands[0]
        self.assertEqual(cmd[-3:],['-m','pbi_linux','_session'])
        self.assertTrue(any(x.startswith('--setenv=PYTHONPATH=') for x in cmd))
        self.assertIn('--setenv=XDG_CURRENT_DESKTOP=GNOME',cmd)
        self.assertIn('MemoryMax=infinity',cmd)
        self.assertIn('MemorySwapMax=infinity',cmd)
        self.assertFalse(any(x.startswith('CPUQuota=') for x in cmd))
        self.assertIn('KillMode=mixed',cmd)
        # One process killed for memory must not stop every open report.
        self.assertIn('OOMPolicy=continue',cmd)
        # The service runs in the home folder; its own modules must load first.
        self.assertEqual(cmd[-4],'-P')

if __name__=='__main__':
    unittest.main()
