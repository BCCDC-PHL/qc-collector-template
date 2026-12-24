import json
import logging
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from unittest import mock

import qc_collector.__main__ as main
import qc_collector.config
import qc_collector.core as core
import qc_collector.parsers as parsers

from qc_collector import jsonl_logging
from qc_collector.jsonl_logging import JsonLinesFormatter
from qc_collector.run_ids import get_sequencer_type, run_id_sort_key

MISEQ_RUN_ID = '240101_M00123_0001_000000000-ABCDE'
NEXTSEQ_RUN_ID = '240301_VH00123_1_AAAAAAAAA'
I100_RUN_ID = '20240201_SH00123_0001_ASC2139476-SC3'
NANOPORE_RUN_ID = '20240401_1200_X1_FAX12345_abcdef12'


class CollectorTestCase(unittest.TestCase):
    """
    Sets up an empty analysis dir, output dir and config in a temporary directory.
    """
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.analysis_by_run_dir = os.path.join(self.dir, 'analysis')
        self.output_dir = os.path.join(self.dir, 'output')
        self.excluded_runs_path = self.write('excluded_runs.csv', '')
        self.config_path = self.write_config({})
        os.makedirs(self.analysis_by_run_dir)

        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)

    def write(self, path, text):
        path = os.path.join(self.dir, path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w') as f:
            f.write(text)
        return path

    def write_config(self, extra):
        return self.write('config.json', json.dumps({
            'analysis_by_run_dir': self.analysis_by_run_dir,
            'output_dir': self.output_dir,
            'excluded_runs_list': self.excluded_runs_path,
            **extra,
        }))

    def add_run(self, run_id, complete=True, fastp='sample_id,total_bases_before_filtering\nS1,100\n', quast=None):
        run_dir = os.path.join('analysis', run_id)
        os.makedirs(os.path.join(self.dir, run_dir))
        if complete:
            self.write(os.path.join(run_dir, 'analysis_complete.json'), '{}')
        if fastp is not None:
            self.write(os.path.join(run_dir, 'S1', 'S1_fastp.csv'), fastp)
        if quast is not None:
            self.write(os.path.join(run_dir, 'S1', 'S1_quast.csv'), quast)

    def load_config(self):
        return qc_collector.config.load_config(self.config_path)

    def run_scan(self):
        return main.run_scan(self.config_path, self.load_config(), threading.Event())

    def read_output(self, *path):
        with open(os.path.join(self.output_dir, *path)) as f:
            return json.load(f)

    def library_qc_path(self, run_id):
        return os.path.join(self.output_dir, 'library-qc', run_id + '_library_qc.json')


class TestRunIds(unittest.TestCase):
    def test_sequencer_types(self):
        self.assertEqual('miseq', get_sequencer_type(MISEQ_RUN_ID))
        self.assertEqual('nextseq', get_sequencer_type(NEXTSEQ_RUN_ID))
        self.assertEqual('i100', get_sequencer_type(I100_RUN_ID))
        self.assertEqual('nanopore', get_sequencer_type(NANOPORE_RUN_ID))

    def test_whole_run_id_must_match(self):
        self.assertIsNone(get_sequencer_type(MISEQ_RUN_ID + '_old'))
        self.assertIsNone(get_sequencer_type('reports'))

    def test_sorts_by_date_across_formats(self):
        run_ids = [NANOPORE_RUN_ID, I100_RUN_ID, NEXTSEQ_RUN_ID, MISEQ_RUN_ID]
        self.assertEqual(
            [MISEQ_RUN_ID, I100_RUN_ID, NEXTSEQ_RUN_ID, NANOPORE_RUN_ID],
            sorted(run_ids, key=run_id_sort_key))


class TestConfig(CollectorTestCase):
    def test_excluded_runs(self):
        self.write('excluded_runs.csv', '# comment\n\n  # indented\nR1\nR2 # bad run\nR3,some reason\n')
        self.assertEqual({'R1', 'R2', 'R3'}, self.load_config()['excluded_runs'])

    def test_excluded_runs_list_is_optional(self):
        self.write_config({'excluded_runs_list': None})
        self.assertEqual(set(), self.load_config()['excluded_runs'])

    def test_missing_required_key(self):
        self.write('config.json', '{"output_dir": "x"}')
        with self.assertRaisesRegex(ValueError, 'analysis_by_run_dir'):
            self.load_config()

    def test_not_an_object(self):
        self.write('config.json', '[]')
        with self.assertRaises(ValueError):
            self.load_config()

    def test_reload_keeps_previous_config_on_failure(self):
        previous = self.load_config()
        self.write('config.json', '{')
        self.assertIs(previous, main.reload_config(self.config_path, previous))


class TestScanInterval(CollectorTestCase):
    def test_valid(self):
        self.assertEqual(10.0, main.get_scan_interval_seconds({'scan_interval_seconds': '10'}))
        self.assertEqual(3600.0, main.get_scan_interval_seconds({}))

    def test_invalid_values_fall_back_to_default(self):
        for value in [0, -1, 'nan', 'inf', 1e12, 10 ** 400, None, 'soon', []]:
            with self.subTest(value=value):
                self.assertEqual(3600.0, main.get_scan_interval_seconds({'scan_interval_seconds': value}))


class TestParsers(CollectorTestCase):
    def test_missing_columns_and_short_rows(self):
        path = self.write('fastp.csv', 'sample_id,total_bases_before_filtering,q20_rate_before_filtering\nS1,100,0.9\nS2\n')
        records = parsers.parse_fastp(path)
        self.assertEqual([100, None], [r['total_bases_before_filtering'] for r in records])
        self.assertEqual([0.9, None], [r['q20_rate_before_filtering'] for r in records])
        self.assertIsNone(records[0]['q30_rate_before_filtering'])

    def test_missing_columns_are_logged(self):
        logging.disable(logging.NOTSET)
        path = self.write('fastp.csv', 'sample_id\nS1\n')
        with self.assertLogs(level='WARNING') as logs:
            parsers.parse_fastp(path)
        self.assertEqual('csv_columns_missing', logs.records[0].msg['event_type'])


class TestFindLibraryId(unittest.TestCase):
    def test_library_ids_with_underscores(self):
        self.assertEqual('S_1', core.find_library_id('S_1_shovill', ['S', 'S_1', 'S_10']))
        self.assertEqual('S1', core.find_library_id('S1', ['S1', 'S10']))
        self.assertIsNone(core.find_library_id('S10_shovill', ['S1']))


class TestRunScan(CollectorTestCase):
    def test_collects_library_qc(self):
        self.add_run(MISEQ_RUN_ID, quast='assembly_id,total_length,num_contigs,assembly_N50\nS1_shovill,5000,3,2000\n')
        self.run_scan()
        self.assertEqual([{
            'library_id': 'S1',
            'num_bases': 100,
            'assembly_length': 5000,
            'assembly_num_contigs': 3,
            'assembly_N50': 2000,
        }], self.read_output('library-qc', MISEQ_RUN_ID + '_library_qc.json'))

    def test_runs_file_lists_completed_runs_in_date_order(self):
        self.write('excluded_runs.csv', NANOPORE_RUN_ID)
        self.add_run(NANOPORE_RUN_ID)
        self.add_run(NEXTSEQ_RUN_ID)
        self.add_run(I100_RUN_ID)
        self.add_run(MISEQ_RUN_ID, complete=False)
        self.run_scan()
        self.assertEqual([
            {'run_id': I100_RUN_ID, 'sequencer_type': 'i100'},
            {'run_id': NEXTSEQ_RUN_ID, 'sequencer_type': 'nextseq'},
        ], self.read_output('sequencing_runs.json'))

    def test_missing_metrics_are_retried(self):
        self.add_run(MISEQ_RUN_ID, fastp=None)
        self.run_scan()
        self.assertFalse(os.path.exists(self.library_qc_path(MISEQ_RUN_ID)))

        self.write(f'analysis/{MISEQ_RUN_ID}/S1/S1_fastp.csv', 'sample_id,total_bases_before_filtering\nS1,100\n')
        self.run_scan()
        self.assertTrue(os.path.exists(self.library_qc_path(MISEQ_RUN_ID)))

    def test_existing_output_is_not_regenerated(self):
        self.add_run(MISEQ_RUN_ID)
        self.write(f'output/library-qc/{MISEQ_RUN_ID}_library_qc.json', '[]')
        self.run_scan()
        self.assertEqual([], self.read_output('library-qc', MISEQ_RUN_ID + '_library_qc.json'))

    def test_failure_in_one_run_does_not_stop_the_scan(self):
        self.add_run(MISEQ_RUN_ID, fastp='wrong_header\nS1\n')
        self.add_run(NEXTSEQ_RUN_ID)
        self.run_scan()
        self.assertFalse(os.path.exists(self.library_qc_path(MISEQ_RUN_ID)))
        self.assertTrue(os.path.exists(self.library_qc_path(NEXTSEQ_RUN_ID)))

    def test_run_excluded_during_scan_is_not_collected(self):
        self.add_run(MISEQ_RUN_ID)
        self.add_run(NEXTSEQ_RUN_ID)
        collect_outputs = core.collect_outputs

        def collect_then_exclude(config, analysis_dir):
            collect_outputs(config, analysis_dir)
            self.write('excluded_runs.csv', NEXTSEQ_RUN_ID)

        with mock.patch.object(core, 'collect_outputs', collect_then_exclude):
            self.run_scan()
        self.assertTrue(os.path.exists(self.library_qc_path(MISEQ_RUN_ID)))
        self.assertFalse(os.path.exists(self.library_qc_path(NEXTSEQ_RUN_ID)))


class TestLogging(unittest.TestCase):
    def format(self, msg, exc_info=None):
        record = logging.LogRecord('test', logging.ERROR, __file__, 1, msg, (), exc_info)
        return json.loads(JsonLinesFormatter().format(record))

    def test_exception_is_top_level(self):
        try:
            raise ValueError('oops')
        except ValueError:
            entry = self.format({'event_type': 'failed'}, sys.exc_info())
        self.assertEqual({'event_type': 'failed'}, entry['message'])
        self.assertIn('ValueError: oops', entry['exception'])

    def test_string_messages_are_wrapped(self):
        self.assertEqual({'event_type': 'log_message', 'text': 'hello'}, self.format('hello')['message'])


class TestLogFile(CollectorTestCase):
    def test_log_file_is_appended_to_and_rotated(self):
        log_file = os.path.join(self.dir, 'logs', 'collector.log.jsonl')
        for _ in range(2):
            handler = jsonl_logging.make_log_handler(log_file, 1)
            handler.emit(logging.makeLogRecord({'msg': 'line'}))
            handler.close()
        with open(log_file) as f:
            self.assertEqual('line\nline\n', f.read())

        # A log that was last written on an earlier day is rotated, even if the
        # collector wasn't running at midnight. Only one rotated log is kept.
        two_days_ago = time.time() - 2 * 24 * 3600
        os.utime(log_file, (two_days_ago, two_days_ago))
        self.write('logs/collector.log.jsonl.2020-01-01', 'old')
        handler = jsonl_logging.make_log_handler(log_file, 1)
        handler.emit(logging.makeLogRecord({'msg': 'new'}))
        handler.close()
        with open(log_file) as f:
            self.assertEqual('new\n', f.read())
        rotated = [name for name in os.listdir(os.path.dirname(log_file)) if name != 'collector.log.jsonl']
        self.assertEqual(1, len(rotated))
        self.assertNotIn('collector.log.jsonl.2020-01-01', rotated)


class TestCommandLine(CollectorTestCase):
    def run_once(self):
        return subprocess.run(
            [sys.executable, '-m', 'qc_collector', '--config', self.config_path, '--once'],
            stderr=subprocess.PIPE, text=True, timeout=30)

    def event_types(self, result):
        return [json.loads(line)['message']['event_type'] for line in result.stderr.splitlines()]

    def test_once(self):
        self.add_run(MISEQ_RUN_ID)
        result = self.run_once()
        self.assertEqual(0, result.returncode)
        self.assertEqual('scan_complete', self.event_types(result)[-1])

    def test_once_scan_failed(self):
        self.write_config({'analysis_by_run_dir': os.path.join(self.dir, 'missing')})
        result = self.run_once()
        self.assertEqual(1, result.returncode)
        self.assertEqual('scan_failed', self.event_types(result)[-1])

    def test_invalid_config(self):
        self.write('config.json', '{}')
        result = self.run_once()
        self.assertEqual(1, result.returncode)
        self.assertEqual(['load_config_failed'], self.event_types(result))


if __name__ == '__main__':
    unittest.main()
