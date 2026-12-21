import copy
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import yaml
from unittest.mock import patch
spec = importlib.util.spec_from_file_location('acceptance', Path(__file__).resolve().parents[1] / 'scripts/browser_acceptance.py')
a = importlib.util.module_from_spec(spec); spec.loader.exec_module(a)

class ReceiptTests(unittest.TestCase):
    def test_job_budget_covers_bounded_browser_stages_and_overhead(self):
        workflow = Path(__file__).resolve().parents[1] / '.github/workflows/pr-validation.yml'
        job = yaml.safe_load(workflow.read_text())['jobs']['validate']
        video = next(s for s in job['steps'] if s.get('name') == 'Verify synthetic browser video pipeline')
        # Run 50675935921 spent about 19m before the full browser runner.
        # Reserve 20m for install/build/rules/browser setup, 2m native login,
        # the existing video ceiling, and 1m for receipts/cleanup.
        required_seconds = sum(timeout for _, timeout in a.STAGES) + 120 + 20 * 60 + video['timeout-minutes'] * 60 + 60
        self.assertGreaterEqual(job['timeout-minutes'] * 60, required_seconds)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name); (self.root/'scripts').mkdir()
        (self.root/'frontend/build').mkdir(parents=True)
        (self.root/'frontend/build/rmc-release.json').write_text('{}')
        for name, _ in a.STAGES: (self.root/'scripts'/name).write_text(name)
        self.path = self.root/'receipt.json'
        self.env = dict(RMC_BROWSER_ACCEPTANCE=str(self.path), RMC_CAPTURE_CANDIDATE='a'*40,
                        GITHUB_RUN_ID='123', GITHUB_RUN_ATTEMPT='2')
    def complete(self):
        receipt = a.Acceptance(self.root, self.env)
        with patch.object(a.subprocess,'run') as run:
            for name, timeout in a.STAGES: receipt.run(name,timeout)
            self.assertEqual(run.call_count,8)
            self.assertTrue(all(c.kwargs['check'] for c in run.call_args_list))
        return receipt
    def test_complete_round_trip(self):
        data = self.complete().finish()
        a.validate(json.loads(self.path.read_text()),self.root,self.env)
        self.assertEqual(len(data['stages']),8)
    def progress(self):
        return json.loads(self.path.with_suffix('.progress.json').read_text())
    def test_progress_records_completed_active_and_pending_stages(self):
        receipt = a.Acceptance(self.root, self.env)
        with patch.object(a.subprocess, 'run'):
            receipt.run(*a.STAGES[0])
        def observe_running(*args, **kwargs):
            data = self.progress()
            self.assertEqual(data['status'], 'running')
            self.assertEqual([s['status'] for s in data['stages']],
                             ['passed', 'running'] + ['pending'] * 6)
            self.assertFalse(self.path.exists())
            self.assertEqual(data['candidate_commit'], self.env['RMC_CAPTURE_CANDIDATE'])
            self.assertEqual(data['run_attempt'], '2')
            with self.assertRaises(ValueError): a.validate(data, self.root, self.env)
        with patch.object(a.subprocess, 'run', side_effect=observe_running):
            receipt.run(*a.STAGES[1])
    def test_hard_process_exit_retains_running_diagnostic_without_acceptance(self):
        # Exit without unwinding Python: the pre-execution snapshot must survive.
        command = '''import importlib.util, json, os, sys
spec = importlib.util.spec_from_file_location('acceptance', sys.argv[1])
module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
receipt = module.Acceptance(sys.argv[2], json.loads(sys.argv[3]))
module.subprocess.run = lambda *args, **kwargs: os._exit(23)
receipt.run(*module.STAGES[0])
'''
        result = subprocess.run([sys.executable, '-c', command, str(Path(a.__file__).resolve()),
                                 str(self.root), json.dumps(self.env)], capture_output=True,
                                timeout=10)
        self.assertEqual(result.returncode, 23)
        data = self.progress()
        self.assertEqual(data['status'], 'running')
        self.assertEqual([s['status'] for s in data['stages']], ['running'] + ['pending'] * 7)
        self.assertFalse(self.path.exists())
        with self.assertRaises(ValueError): a.validate(data, self.root, self.env)
    def test_progress_records_bounded_failure_without_exception_content(self):
        for error, status in ((subprocess.TimeoutExpired(['private-command'], 150), 'timeout'),
                              (subprocess.CalledProcessError(1, ['private-command']), 'failed'),
                              (KeyboardInterrupt('private-value'), 'interrupted')):
            with self.subTest(status=status):
                receipt = a.Acceptance(self.root, self.env)
                with patch.object(a.subprocess, 'run', side_effect=error):
                    with self.assertRaises(type(error)): receipt.run(*a.STAGES[0])
                data = self.progress()
                self.assertEqual(data['status'], status)
                self.assertEqual(data['stages'][0]['status'], status)
                self.assertGreaterEqual(data['stages'][0]['elapsed_seconds'], 0)
                self.assertEqual(data['stages'][1]['status'], 'pending')
                self.assertNotIn('private-', json.dumps(data))
                self.assertFalse(self.path.exists())
    def test_progress_replaces_previous_attempt_and_never_validates_as_acceptance(self):
        self.complete().finish()
        data = self.progress()
        self.assertEqual(data['status'], 'completed')
        self.assertTrue(all(s['status'] == 'passed' for s in data['stages']))
        with self.assertRaises(ValueError): a.validate(data, self.root, self.env)
        self.env['GITHUB_RUN_ATTEMPT'] = '3'
        a.Acceptance(self.root, self.env)
        data = self.progress()
        self.assertEqual(data['run_attempt'], '3')
        self.assertTrue(all(s['status'] == 'pending' for s in data['stages']))
        self.assertFalse(self.path.exists())
    def test_progress_marks_incomplete_finish_rejected(self):
        receipt = a.Acceptance(self.root, self.env)
        with self.assertRaises(ValueError): receipt.finish()
        self.assertEqual(self.progress()['status'], 'rejected')
        self.assertFalse(self.path.exists())
    def test_workflow_retains_partial_progress_separately_on_failure(self):
        workflow = Path(__file__).resolve().parents[1] / '.github/workflows/pr-validation.yml'
        steps = yaml.safe_load(workflow.read_text())['jobs']['validate']['steps']
        upload = next(s for s in steps if s.get('name') == 'Retain staged recovery browser diagnostics')
        self.assertEqual(upload['if'], 'always()')
        self.assertIn('${{ runner.temp }}/rmc-browser-acceptance.progress.json', upload['with']['path'].splitlines())
        self.assertNotIn('${{ runner.temp }}/rmc-browser-acceptance.json', upload['with']['path'].splitlines())
    def test_ci_requires_receipt_and_identity_before_execution(self):
        for key in ('RMC_BROWSER_ACCEPTANCE', 'RMC_CAPTURE_CANDIDATE',
                    'GITHUB_RUN_ID', 'GITHUB_RUN_ATTEMPT'):
            for value in (None, ''):
                env = dict(self.env, GITHUB_ACTIONS='true')
                if value is None: del env[key]
                else: env[key] = value
                with self.subTest(key=key, value=value), patch.object(a.subprocess, 'run') as run:
                    with self.assertRaisesRegex(ValueError, key): a.Acceptance(self.root, env)
                    run.assert_not_called()
    def test_local_execution_can_omit_receipt_file(self):
        env = dict(self.env); del env['RMC_BROWSER_ACCEPTANCE']
        receipt = a.Acceptance(self.root, env)
        with patch.object(a.subprocess, 'run'):
            for stage in a.STAGES: receipt.run(*stage)
        a.validate(receipt.finish(), self.root, env)
        self.assertFalse(self.path.exists())
    def test_workflow_producer_and_packager_share_receipt_path(self):
        workflow = Path(__file__).resolve().parents[1] / '.github/workflows/pr-validation.yml'
        steps = yaml.safe_load(workflow.read_text())['jobs']['validate']['steps']
        command = '"$RUNNER_TEMP/rmc-runtime/bin/python" scripts/run_table_browser_test.py'
        producers = [s for s in steps if command in s.get('run', '')]
        installers = [s for s in steps if
                      '"$RUNNER_TEMP/rmc-runtime/bin/python" -m pip install --disable-pip-version-check -r backend/requirements.txt'
                      in s.get('run', '')]
        self.assertEqual(len(installers), 1)
        self.assertEqual(len(producers), 1)
        self.assertLess(steps.index(installers[0]), steps.index(producers[0]))
        self.assertNotIn('continue-on-error', installers[0])
        self.assertNotIn('continue-on-error', producers[0])
        consumers = [s for s in steps if 'python scripts/browser_acceptance.py' in s.get('run', '')]
        self.assertEqual(len(producers), 1); self.assertEqual(len(consumers), 1)
        for key in ('RMC_BROWSER_ACCEPTANCE', 'RMC_CAPTURE_CANDIDATE'):
            self.assertTrue(producers[0].get('env', {}).get(key), key)
            self.assertEqual(producers[0]['env'][key], consumers[0]['env'][key])
        self.assertEqual(producers[0]['env']['RMC_BROWSER_ACCEPTANCE'],
                         '${{ runner.temp }}/rmc-browser-acceptance.json')
    def test_missing_stage_has_no_receipt(self):
        receipt = a.Acceptance(self.root,self.env)
        with patch.object(a.subprocess,'run'):
            for stage in a.STAGES[:-1]: receipt.run(*stage)
        with self.assertRaises(ValueError): receipt.finish()
        self.assertFalse(self.path.exists())
    def test_duplicate_stage_rejected_before_execution(self):
        receipt = a.Acceptance(self.root,self.env)
        with patch.object(a.subprocess,'run') as run:
            receipt.run(*a.STAGES[0])
            with self.assertRaises(ValueError): receipt.run(*a.STAGES[0])
            self.assertEqual(run.call_count,1)
        with self.assertRaises(ValueError): receipt.finish()
    def test_failure_removes_stale_receipt_and_cannot_finish(self):
        self.path.write_text('old acceptance')
        receipt = a.Acceptance(self.root,self.env)
        self.assertFalse(self.path.exists())
        with patch.object(a.subprocess,'run',side_effect=subprocess.CalledProcessError(1,['node'])):
            with self.assertRaises(subprocess.CalledProcessError): receipt.run(*a.STAGES[0])
        with self.assertRaises(ValueError): receipt.finish()
        self.assertFalse(self.path.exists())
    def test_timeout_cannot_finish(self):
        receipt = a.Acceptance(self.root,self.env)
        with patch.object(a.subprocess,'run',side_effect=subprocess.TimeoutExpired(['node'],150)):
            with self.assertRaises(subprocess.TimeoutExpired): receipt.run(*a.STAGES[0])
        with self.assertRaises(ValueError): receipt.finish()
    def test_wrong_candidate_attempt_or_manifest_rejected(self):
        data = self.complete().finish()
        for key in ('candidate_commit','run_id','run_attempt','web_manifest_sha256'):
            changed = copy.deepcopy(data); changed[key] = 'stale'
            with self.subTest(key=key), self.assertRaises(ValueError): a.validate(changed,self.root,self.env)
    def test_modified_scripts_or_manifest_after_execution_rejected(self):
        for path in (self.root/'scripts'/a.STAGES[0][0],self.root/'frontend/build/rmc-release.json'):
            receipt = self.complete(); path.write_text(path.read_text()+'changed')
            with self.assertRaises(ValueError): receipt.finish()
            self.assertFalse(self.path.exists())
    def test_failed_duplicate_or_untrusted_receipt_rejected(self):
        data = self.complete().finish()
        for mutate in (lambda d:d['stages'].pop(),lambda d:d['stages'].append(d['stages'][0]),
                       lambda d:d['stages'][0].update(exit_code=1),lambda d:d.update(signed_device_validation=True)):
            changed = copy.deepcopy(data); mutate(changed)
            with self.assertRaises(ValueError): a.validate(changed,self.root,self.env)

if __name__ == '__main__': unittest.main()

