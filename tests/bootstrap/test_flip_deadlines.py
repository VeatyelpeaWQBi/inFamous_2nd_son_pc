"""Offline frame-budget and trace-join regressions."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
from analyze_flip_deadlines import (command_gap, graphics_bind_split, graphics_draw_phases,
                                    graphics_slice_accounts, registration_reads, slice_budget,
                                    stage_at)
from analyze_super_batch import stats


class FlipDeadlines(unittest.TestCase):
    def test_one_nanosecond_crosses_budget(self):
        result = stats([22.222222, 22.222223])
        self.assertEqual(result['below_45_fps'], 1)
        self.assertLess(result['slowest_flip_fps'], 45)

    def test_poll_after_ready_is_unresolved(self):
        self.assertEqual([stage_at(t, 10, 20, 30) for t in (5, 15, 25, 35)],
                         ['before_registration', 'registered_before_request',
                          'request_before_ready', 'queue_observation_boundary'])

    def test_clip_disjoint_queue_slices(self):
        slices = [(0, 20, 1), (20, 27, 0), (31, 43, 2)]
        self.assertEqual(slice_budget(slices, 15, 40), [7, 14])
        self.assertEqual(slice_budget(slices, 27, 31), [0, 0])

    def test_registration_reads_keep_thread_and_queue_identity(self):
        result = registration_reads(
            dict(flip=8, frame=14, register_gap_ns=100),
            {8: {'flip_eop_register': (200, 3, 17)}},
            {1: (110, 3, 128, 64), 2: (110, 7, 256, 64)},
            {1: (190, 3), 2: (199, 7)}, {1: {(0, 77)}},
            {(0, 77): (500, 12), (1, 77): (500, 12), (0, 76): (505, 12)},
            {(0, 77): 26000000, (1, 77): 3000000, (0, 76): 9000000})
        self.assertEqual(result['count'], 1)
        submission, = result['longest_reads'][0]['declared_dependency_submissions']
        self.assertEqual(submission['envelope_ns'], 26000000)
        self.assertEqual(submission['peer_envelopes']['p50_ms'], 9)

    def test_registration_gap_separates_queue_wakeup_from_graphics_slices(self):
        slices = [(90, 110, 0), (120, 180, 1), (180, 250, 0), (250, 260, 2)]
        gap = command_gap(slices, 100, 200)
        self.assertEqual(gap['gfx_ns'], 30)
        self.assertEqual(gap['other_ns'], 60)
        self.assertEqual(gap['wakeup_ns'], 0)
        self.assertEqual(gap['packet_ns'], 20)
        self.assertEqual((gap['gfx_slices'], gap['other_slices'], gap['longest_gfx_ns']), (2, 1, 70))

    def test_wakeup_is_the_first_graphics_slice_after_registration(self):
        gap = command_gap([(150, 190, 0), (190, 210, 0)], 100, 200)
        self.assertEqual((gap['wakeup_ns'], gap['packet_ns'], gap['gfx_ns']), (50, 10, 50))

    def test_shared_endpoint_belongs_to_the_earlier_slice(self):
        gap = command_gap([(0, 100, 0), (100, 150, 0)], 0, 100)
        self.assertEqual(gap['packet_ns'], 100)
        self.assertEqual(gap['gfx_slices'], 1)

    def test_callback_before_registration_is_rejected(self):
        with self.assertRaises(ValueError):
            command_gap([(0, 10, 0)], 20, 10)

    def test_slice_account_subtracts_draw_and_wait_from_the_whole_slice(self):
        cohort = [dict(offset_ns=0, flip=1, empty=[dict(stage='registered_before_request')])]
        flips = {1: {'flip_eop_register': (100, 0, 0)}}
        result = graphics_slice_accounts(
            cohort, flips, {1: 200},
            [(100, 180, 7), (180, 250, 8), (300, 400, 9)],
            {7: (50, 10, 3, 1), 8: (5, 0, 1, 0), 9: (1000, 0, 1, 0)})
        self.assertEqual(result['frames'], 1)
        self.assertEqual(result['incomplete'], 0)
        self.assertEqual(result['draw']['mean_ms'], 55 / 1e6)
        self.assertEqual(result['wait']['mean_ms'], 10 / 1e6)
        self.assertEqual(result['other']['mean_ms'], 85 / 1e6)
        self.assertEqual((result['draws']['p50'], result['waits']['p50']), (4, 1))

    def test_missing_slice_account_excludes_the_frame(self):
        cohort = [dict(offset_ns=0, flip=1, empty=[dict(stage='registered_before_request')])]
        result = graphics_slice_accounts(
            cohort, {1: {'flip_eop_register': (100, 0, 0)}}, {1: 200},
            [(100, 180, 7)], {})
        self.assertEqual((result['frames'], result['incomplete']), (0, 1))

    def test_negative_slice_remainder_is_counted(self):
        cohort = [dict(offset_ns=0, flip=1, empty=[dict(stage='registered_before_request')])]
        result = graphics_slice_accounts(
            cohort, {1: {'flip_eop_register': (0, 0, 0)}}, {1: 100},
            [(0, 10, 4)], {4: (8, 7, 1, 1)})
        self.assertEqual(result['negative_slices'], 1)
        self.assertEqual(result['other']['mean_ms'], -5 / 1e6)

    def test_draw_phases_sum_both_paths(self):
        cohort = [dict(offset_ns=0, flip=1, empty=[dict(stage='registered_before_request')])]
        result = graphics_draw_phases(
            cohort, {1: {'flip_eop_register': (0, 0, 0)}}, {1: 100},
            [(0, 80, 3)], {3: (1, 2, 3, 4)}, {3: (5, 6, 7, 8)}, {3: (9, 10)})
        self.assertEqual(result['frames'], 1)
        self.assertEqual([result['phases'][name]['mean_ms'] for name in (
            'prelude', 'pipeline', 'state', 'resources', 'attachments', 'descriptors',
            'rendering', 'draw_tail')], [n / 1e6 for n in range(1, 9)])
        self.assertEqual((result['direct']['p50'], result['indirect']['p50']), (9, 10))

    def test_bind_split_keeps_buffers_textures_and_dma(self):
        cohort = [dict(offset_ns=0, flip=1, empty=[dict(stage='registered_before_request')])]
        result = graphics_bind_split(
            cohort, {1: {'flip_eop_register': (0, 0, 0)}}, {1: 50},
            [(0, 40, 2), (80, 90, 3)], {2: (10, 20, 3)})
        self.assertEqual(result['frames'], 1)
        self.assertEqual(result['buffers']['mean_ms'], 10 / 1e6)
        self.assertEqual(result['textures']['mean_ms'], 20 / 1e6)
        self.assertEqual(result['dma']['mean_ms'], 3 / 1e6)
