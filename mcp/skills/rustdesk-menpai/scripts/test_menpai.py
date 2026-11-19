#!/usr/bin/env python3
"""Unit tests for the menpai runner's pure logic: screen classification,
task-counter parsing, config validation, chain/end bookkeeping, node
selection. No I/O, no OCR — items are plain dicts."""
from __future__ import annotations

import sys
from pathlib import Path
import unittest
from unittest import mock

from PIL import Image

sys.path.append(str(Path(__file__).resolve().parents[2]))
import menpai
from menpai import (MENU_HEAD, MENU_OPTS, OCCLUSION_MASK, TASK_BOX, TOP_BAR,
                    MenpaiWorkflow, recognize, build_screens, build_workflow,
                    battle_hits, bookkeep, clamp_box, hold_for_frame,
                    hold_for_vision, mask_strips, nodes_for_state,
                    occlusion_summary, occlusion_violations, point_in_strips,
                    resume_after_frame, resume_after_vision, task_n_of,
                    validate, StaleFrame, require_fresh_frame)


def item(text, x, y, score=.9):
    return dict(text=text, x=x, y=y, w=.08, h=.03, score=score)


CFG = dict(device='pc1', calibrated=True, native_resolution=[1920, 1080],
           windows=[dict(name='left', rect=[0, 0, 1000, 800], device='pc1'),
                    dict(name='right', rect=[0, 0, 1000, 800], device='pc2')],
           activity_button=[.28, 0, .1, .11], activity_list_scroll=[.45, .25, .35, .4])


def wf():
    return MenpaiWorkflow(build_screens(), build_workflow(CFG).nodes.values())


def top_bar():
    return [item('活动', .30, .05), item('排行', .37, .05), item('指引', .23, .05)]


class Classify(unittest.TestCase):
    def test_normal_map_without_menpai_task(self):
        items = top_bar() + [item('天地棋局·车迟祈雨', .80, .20), item('探索车迟神庙', .82, .24)]
        self.assertEqual(wf().classify(items), 'normal')

    def test_task_protector(self):
        items = top_bar() + [item('门派闯关(5/14)', .80, .20), item('挑战月宫护法', .80, .24)]
        self.assertEqual(wf().classify(items), 'task_protector')

    def test_task_claim(self):
        items = top_bar() + [item('门派闯关·领取任务', .80, .20), item('领取门派闯关任务', .80, .24)]
        self.assertEqual(wf().classify(items), 'task_claim')

    def test_task_frame_with_battle_cancel_stays_battle(self):
        # battle-fade transition: panel readable while the battle 取消
        # lingers — must stay battle (never click a task entry mid-fade)
        for name, subtitle in (('task_protector', '挑战月宫护法'),
                               ('task_claim', '领取门派闯关任务')):
            items = top_bar() + [item('门派闯关(5/14)', .80, .20),
                                 item(subtitle, .80, .24), item('取消', .94, .95)]
            self.assertEqual(wf().classify(items), 'battle', name)

    def test_claim_entry_with_clipped_title(self):
        # OCR often clips 门派 off the stylized title; 闯关 must suffice.
        items = top_bar() + [item('闯关(14/14)', .80, .20), item('领取任务', .80, .24)]
        self.assertEqual(wf().classify(items), 'task_claim')

    def test_messenger_menu(self):
        items = top_bar() + [item('请选择要做的事', .74, .47), item('活动说明', .78, .55),
                             item('门派乱斗', .78, .63), item('门派闯关', .78, .71)]
        self.assertEqual(wf().classify(items), 'messenger_menu')

    def test_claim_menu(self):
        items = top_bar() + [item('请选择要做的事', .74, .47), item('领取任务', .78, .60),
                             item('便捷组队', .78, .68)]
        self.assertEqual(wf().classify(items), 'claim_menu')

    def test_protector_menu(self):
        items = top_bar() + [item('请选择要做的事', .74, .62), item('进入战斗', .78, .70)]
        self.assertEqual(wf().classify(items), 'protector_menu')

    def test_activity_panel(self):
        items = [item('活动', .50, .10), item('日常活动', .12, .20),
                 item('门派争霸', .40, .25), item('参加', .55, .26)]
        self.assertEqual(wf().classify(items), 'activity_panel')

    def test_battle_toolbar(self):
        items = [item('法术', .60, .80), item('攻击', .68, .80), item('自动', .84, .80)]
        self.assertEqual(wf().classify(items), 'battle')

    def test_battle_round_cancel(self):
        items = [item('2', .48, .05), item('取消', .94, .88)]
        self.assertEqual(wf().classify(items), 'battle')

    def test_menu_misread_never_looking_ended(self):
        # Menu options visible but 请选择要做的事 misread → unknown, not normal.
        items = top_bar() + [item('进入战斗', .78, .70)]
        self.assertEqual(wf().classify(items), 'unknown')

    def test_chat_bubble_does_not_block_normal(self):
        items = top_bar() + [item('快去挑战月宫护法吧', .35, .85), item('你获得了3126点队伍长额外经验', .1, .93)]
        self.assertEqual(wf().classify(items), 'normal')

    def test_battle_transition_frame_is_not_normal(self):
        # battle starting while map elements are still readable: the strong
        # 取消 vetoes normal (misclicking the activity button mid-battle)
        items = top_bar() + [item('取消', .94, .95)]
        self.assertEqual(wf().classify(items), 'battle')


class Recognize(unittest.TestCase):
    """recognize() band cascade with the OCR engine patched out (offline)."""

    def test_top_bar_1x_whiff_recovers_at_2x(self):
        # 2026-11-16 live: Apple Vision read nothing off a perfectly legible
        # top strip at 1x. Without the @2x retry the items lack every anchor
        # label and the startup alignment guard pauses an aligned window on
        # its very first frame.
        calls = []

        def fake_region_ocr(img, box, scale=1):
            calls.append((box, scale))
            if box == TOP_BAR:
                return top_bar() if scale == 2 else []
            if box == MENU_HEAD:
                return [item('请选择要做的事', .74, .47)]
            if box == MENU_OPTS:
                return [item('活动说明', .78, .55), item('门派乱斗', .78, .63),
                        item('门派闯关', .78, .71)]
            return []

        with mock.patch.object(menpai, 'region_ocr', fake_region_ocr):
            obs, items = recognize(Image.new('RGB', (320, 240)), wf())
        self.assertEqual(obs['state'], 'messenger_menu')
        self.assertIn((TOP_BAR, 2), calls)
        # the anchor guard's raw material is present in the merged items
        self.assertTrue(any('指引' in it['text'] for it in items))

    def test_top_bar_partial_whiff_recovers_at_2x(self):
        # 2026-11-16 21:00 live: 1x read clock/city/coords but garbled the
        # whole button row — items non-empty, anchor labels absent. The
        # retry must key on the missing labels, not on empty items.
        calls = []

        def fake_region_ocr(img, box, scale=1):
            calls.append((box, scale))
            if box == TOP_BAR:
                if scale == 1:
                    return [item('21:00', .07, .00, .3), item('长安城', .11, .03),
                            item('子时（160.112）', .07, .07, .5)]
                return top_bar() + [item('长安城', .11, .03)]
            if box == MENU_HEAD:
                return [item('请选择要做的事', .74, .47)]
            if box == MENU_OPTS:
                return [item('门派闯关', .78, .71)]
            return []

        with mock.patch.object(menpai, 'region_ocr', fake_region_ocr):
            obs, items = recognize(Image.new('RGB', (320, 240)), wf())
        self.assertEqual(obs['state'], 'messenger_menu')
        self.assertIn((TOP_BAR, 2), calls)
        self.assertTrue(any('活动' in it['text'] for it in items))

    def test_active_anchor_hit_skips_ocr(self):
        # 2026-11-16: every Vision request compiles an ANE program and the
        # engine exhausts under sustained load; battle maintenance must be
        # pixel-only when the anchors still match.
        calls = []

        def fail_region_ocr(img, box, scale=1):
            calls.append(box)
            raise AssertionError('OCR reached during anchor-maintained battle')

        anchors = mock.Mock()
        anchors.matches.return_value = True
        with mock.patch.object(menpai, 'region_ocr', fail_region_ocr):
            obs, items = recognize(Image.new('RGB', (320, 240)), wf(),
                                   anchors=anchors, active=True)
        self.assertEqual(obs['state'], 'battle')
        self.assertEqual(obs['source'], 'local_battle_anchors')
        self.assertEqual(items, [])
        self.assertEqual(calls, [])

    def test_active_anchor_miss_falls_back_to_ocr(self):
        calls = []

        def fake_region_ocr(img, box, scale=1):
            calls.append((box, scale))
            if box == TOP_BAR:
                return top_bar()
            if box == MENU_HEAD:
                return [item('请选择要做的事', .74, .47)]
            if box == MENU_OPTS:
                return [item('门派闯关', .78, .71)]
            return []

        anchors = mock.Mock()
        anchors.matches.return_value = False
        with mock.patch.object(menpai, 'region_ocr', fake_region_ocr):
            obs, items = recognize(Image.new('RGB', (320, 240)), wf(),
                                   anchors=anchors, active=True)
        self.assertEqual(obs['state'], 'messenger_menu')
        self.assertIn((TOP_BAR, 1), calls)

    def test_top_bar_1x_hit_skips_2x(self):
        calls = []

        def fake_region_ocr(img, box, scale=1):
            calls.append((box, scale))
            if box == TOP_BAR:
                return top_bar()
            if box == MENU_HEAD:
                return [item('请选择要做的事', .74, .47)]
            if box == MENU_OPTS:
                return [item('门派乱斗', .78, .63)]
            return []

        with mock.patch.object(menpai, 'region_ocr', fake_region_ocr):
            obs, items = recognize(Image.new('RGB', (320, 240)), wf())
        self.assertNotIn((TOP_BAR, 2), calls)
        self.assertTrue(any('排行' in it['text'] for it in items))


class TaskCounter(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(task_n_of([item('门派闯关(5/14)', .8, .2)]), (5, 14))
        self.assertEqual(task_n_of([item('门派闯关（13/14）', .8, .2)]), (13, 14))
        self.assertEqual(task_n_of([item('闯关1/14', .8, .2)]), (1, 14))

    def test_no_counter_on_claim_entry(self):
        self.assertEqual(task_n_of([item('门派闯关·领取任务', .8, .2)]), (None, None))
        self.assertEqual(task_n_of([]), (None, None))

    def test_ignores_other_digit_lines(self):
        self.assertEqual(task_n_of([item('竞技场22:00开启', .8, .2)]), (None, None))


class BattleHits(unittest.TestCase):
    def test_needs_evidence(self):
        self.assertFalse(battle_hits([item('法术', .6, .8), item('攻击', .68, .8)]))
        self.assertTrue(battle_hits([item('法术', .6, .8), item('攻击', .68, .8),
                                     item('道具', .74, .8)]))
        # icon-only menpai battles: a confident 取消 in the bottom-right
        # control slot is battle; a weak read is not
        self.assertTrue(battle_hits([item('取消', .94, .95)]))
        self.assertFalse(battle_hits([item('取消', .94, .95, score=.3)]))
        # 取消 outside the control slot is not battle evidence
        self.assertFalse(battle_hits([item('取消', .50, .50)]))


class Bookkeep(unittest.TestCase):
    def test_battle_unknown_keeps_waiting_without_a_close_node(self):
        s = self.base()
        bookkeep(s, dict(state='battle'), 0, {})
        for t in (1, 60, 1000):
            bookkeep(s, dict(state='unknown'), t, {})
            self.assertEqual(list(build_workflow(CFG).nodes_for('unknown')), [])
        self.assertTrue(s['active'])
        self.assertEqual(s['count'], 0)
        self.assertNotIn('paused', s)

    def base(self):
        return dict(count=0, active=False, battle_seen=False, chain=False,
                    task_n=None, task_total=None, ended=None)

    def test_digit_flicker_preserves_last_known_counter(self):
        # a task_protector frame where the digits misread must not clobber
        # the last known N/14 (the end-of-activity count depends on it)
        s = self.base()
        bookkeep(s, dict(state='task_protector', task_n=14, task_total=14), 1.0, dict())
        bookkeep(s, dict(state='task_protector', task_n=None, task_total=None), 2.0, dict())
        self.assertEqual((s['task_n'], s['task_total']), (14, 14))

    def test_claim_completes_chain(self):
        s = self.base()
        cfg = dict(end_grace=30)
        t = 100.0
        bookkeep(s, dict(state='task_protector', task_n=14, task_total=14), t, cfg)
        bookkeep(s, dict(state='battle'), t+1, cfg)
        bookkeep(s, dict(state='task_claim'), t+2, cfg)
        self.assertEqual(s['count'], 1)
        self.assertFalse(s.get('chain'))
        self.assertNotIn('paused', s)

    def test_claim_without_battle_neither_counts_nor_pauses(self):
        # takeover joining at the claim screen: proceed, but don't fabricate
        # a count for battles we never observed
        s = self.base()
        s['chain'] = True
        bookkeep(s, dict(state='task_claim'), 1.0, dict(end_grace=30))
        self.assertEqual(s['count'], 0)
        self.assertNotIn('paused', s)

    def test_end_after_bare_map_grace(self):
        s = self.base()
        cfg = dict(end_grace=30)
        t = 100.0
        bookkeep(s, dict(state='battle'), t, cfg)
        bookkeep(s, dict(state='normal'), t+5, cfg)
        self.assertIsNone(s['ended'])
        bookkeep(s, dict(state='normal'), t+20, cfg)
        self.assertIsNone(s['ended'])
        bookkeep(s, dict(state='normal'), t+35, cfg)
        self.assertIn('activity over', s['ended'])

    def test_end_completes_final_chain(self):
        s = self.base()
        cfg = dict(end_grace=30)
        t = 100.0
        bookkeep(s, dict(state='task_protector', task_n=14, task_total=14), t, cfg)
        bookkeep(s, dict(state='battle'), t+1, cfg)
        bookkeep(s, dict(state='normal'), t+5, cfg)
        bookkeep(s, dict(state='normal'), t+40, cfg)
        self.assertEqual(s['count'], 1)
        self.assertIn('activity over', s['ended'])

    def test_end_mid_chain_does_not_count(self):
        s = self.base()
        cfg = dict(end_grace=30)
        bookkeep(s, dict(state='task_protector', task_n=7, task_total=14), 1.0, cfg)
        bookkeep(s, dict(state='battle'), 2.0, cfg)
        bookkeep(s, dict(state='normal'), 5.0, cfg)
        bookkeep(s, dict(state='normal'), 40.0, cfg)
        self.assertEqual(s['count'], 0)
        self.assertIn('activity over', s['ended'])

    def test_bare_map_before_any_battle_not_ended(self):
        s = self.base()
        bookkeep(s, dict(state='normal'), 1.0, dict(end_grace=30))
        bookkeep(s, dict(state='normal'), 100.0, dict(end_grace=30))
        self.assertIsNone(s['ended'])

    def test_new_chain_resets_battle_seen_on_claim_confirm(self):
        # runner-side: claim_task confirmation resets battle evidence
        s = self.base()
        s.update(battle_seen=True, chain=True)
        s['battle_seen'] = False  # what the runner does on confirmed == 'claim_task'
        s['chain'] = True
        bookkeep(s, dict(state='task_protector', task_n=1, task_total=14), 1.0, dict())
        self.assertTrue(s['chain'])


class Validate(unittest.TestCase):
    def test_ok(self):
        validate(CFG, 20)

    def test_leader_window_limits(self):
        validate({**CFG, 'windows': CFG['windows'][:1]}, 20)
        third = dict(CFG['windows'][0], name='third', device='pc3')
        for windows in ([], CFG['windows']+[third]):
            with self.assertRaisesRegex(ValueError, '1..2 leader windows'):
                validate({**CFG, 'windows': windows}, 20)

    def test_rejects_uncalibrated(self):
        with self.assertRaises(ValueError):
            validate({**CFG, 'calibrated': False}, 20)

    def test_rejects_overlapping_windows(self):
        bad = {**CFG, 'windows': [dict(name='a', rect=[0, 0, 1000, 800], device='pc1'),
                                  dict(name='b', rect=[500, 0, 1000, 800], device='pc1')]}
        with self.assertRaises(ValueError):
            validate(bad, 20)

    def test_rejects_bad_end_grace(self):
        with self.assertRaises(ValueError):
            validate({**CFG, 'end_grace': 3}, 20)

    def test_rejects_rounds_out_of_range(self):
        with self.assertRaises(ValueError):
            validate(CFG, 51)


class Nodes(unittest.TestCase):
    def test_one_node_per_state(self):
        w = build_workflow(CFG)
        for state, node in [('normal', 'open_activity'), ('activity_panel', 'join_entry'),
                            ('messenger_menu', 'select_menpai'), ('claim_menu', 'claim_task'),
                            ('task_protector', 'goto_protector'),
                            ('protector_menu', 'enter_fight'), ('task_claim', 'reclaim_loop')]:
            got = w.nodes_for(state)
            self.assertEqual([n.id for n in got], [node], state)

    def test_no_nodes_while_battle_or_normal_after_map(self):
        w = build_workflow(CFG)
        self.assertEqual(w.nodes_for('battle'), [])
        self.assertEqual(w.nodes_for('unknown'), [])

    def test_post_battle_normal_has_no_nodes(self):
        # Post-battle bare map belongs to the end-grace observation;
        # open_activity would navigate away and break both the next-task
        # takeover and the end detection (2026-11-16 live7).
        w = wf()
        self.assertEqual(nodes_for_state(w, dict(battle_seen=True), 'normal'), [])
        # pre-claim start path keeps the activity entry
        self.assertTrue(nodes_for_state(w, dict(battle_seen=False), 'normal'))
        # non-normal screens are unaffected
        self.assertTrue(nodes_for_state(w, dict(battle_seen=True), 'task_protector'))

    def test_action_timeouts_are_capped_at_20_seconds(self):
        w = build_workflow(CFG)
        self.assertTrue(w.nodes)
        self.assertLessEqual(max(node.timeout for node in w.nodes.values()), 20)

    def test_expect_targets(self):
        w = build_workflow(CFG)
        self.assertIn('protector_menu', w.nodes['goto_protector'].expect)
        self.assertIn('claim_menu', w.nodes['reclaim_loop'].expect)
        self.assertIn('task_protector', w.nodes['claim_task'].expect)


class Occlusion(unittest.TestCase):
    RIGHT_STRIP = [(.98, 0, .02, 1)]   # right-top neighbor over the task panel edge

    def test_clamp_box_moves_target_off_edge_strips(self):
        x, y, w, h = clamp_box((.9, .15, .1, .05), self.RIGHT_STRIP)
        self.assertAlmostEqual(x+w, .98)
        self.assertAlmostEqual(w, .08)
        x, y, w, h = clamp_box((0, .5, .2, .1), [(0, 0, .02, 1)])
        self.assertAlmostEqual(x, .02)
        self.assertAlmostEqual(w, .18)

    def test_clamp_box_interior_target_untouched(self):
        self.assertEqual(clamp_box((.3, .5, .1, .05), self.RIGHT_STRIP), (.3, .5, .1, .05))

    def test_clamp_box_fully_covered_target_collapses(self):
        self.assertLessEqual(clamp_box((.9, .15, .1, .05), [(.8, 0, .25, 1)])[2], 0)

    def test_point_in_strips(self):
        self.assertTrue(point_in_strips(.99, .5, self.RIGHT_STRIP))
        self.assertFalse(point_in_strips(.5, .5, self.RIGHT_STRIP))
        self.assertFalse(point_in_strips(.5, .5, []))

    def test_mask_strips_paints_only_covered_pixels(self):
        img = Image.new('RGB', (1000, 750), (10, 20, 30))
        mask_strips(img, self.RIGHT_STRIP)
        self.assertEqual(img.getpixel((500, 375)), (10, 20, 30))
        self.assertEqual(img.getpixel((995, 10)), OCCLUSION_MASK)
        self.assertEqual(img.getpixel((970, 10)), (10, 20, 30))

    def test_summary_reports_band_coverage_and_refusal_threshold(self):
        cfg = dict(device='pc1', windows=[dict(name='w1', device='pc1',
                                               occlusion=[list(s) for s in self.RIGHT_STRIP])])
        report = occlusion_summary(cfg)
        # strip covers the right 2% of the window → 2%·0.24/0.072 of the task band
        self.assertAlmostEqual(report[0]['covered']['task_panel'], .0667, places=3)
        self.assertEqual(occlusion_violations(report), [])
        cfg['windows'][0]['occlusion'] = [[.75, 0, .25, 1]]  # task panel mostly dead
        self.assertEqual(occlusion_violations(occlusion_summary(cfg)), ['w1'])

    def test_legacy_config_without_strips_reports_zero_coverage(self):
        cfg = dict(device='pc1', windows=[dict(name='w1', device='pc1')])
        report = occlusion_summary(cfg)
        self.assertEqual(report[0]['covered'],
                         {'top_bar': 0, 'task_panel': 0, 'menu_buttons': 0})
        self.assertEqual(occlusion_violations(report), [])


class FrameFreshness(unittest.TestCase):
    def test_stale_and_missing_metadata_rejected(self):
        for note in ('frame_seq=15 stale=True', 'frame_seq=15', 'stale=False', ''):
            with self.assertRaises(StaleFrame):
                require_fresh_frame(note)
        require_fresh_frame('frame_seq=16 stale=False')

    def test_stale_does_not_confirm_pending_or_end_activity(self):
        s = dict(pending='goto_protector', sent=10, done_since=12, count=3)
        hold_for_frame(s, 15)
        hold_for_frame(s, 20)
        self.assertEqual(s['frame_wait_since'], 15)
        self.assertEqual(s['seen'], 'stale')
        self.assertEqual(s['pending'], 'goto_protector')
        self.assertEqual(s['count'], 3)
        self.assertNotIn('done_since', s)
        resume_after_frame(s, 25)
        self.assertEqual(s['sent'], 20)
        self.assertNotIn('warning', s)
        self.assertNotIn('frame_wait_since', s)

    def test_vision_outage_is_not_transport_stale(self):
        # 2026-11-16 live3: OCR outage was reported through hold_for_frame
        # as state=stale/source=transport — a false 'no new decoded frame'
        # claim for a frame that had just passed the freshness check. The
        # two waits must stay distinct states.
        s = dict(pending='enter_fight', sent=10, done_since=12)
        hold_for_vision(s, 15)
        self.assertEqual(s['observation']['state'], 'vision_outage')
        self.assertEqual(s['observation']['source'], 'ocr')
        self.assertNotIn('frame_wait_since', s)
        self.assertEqual(s['vision_wait_since'], 15)
        self.assertEqual(s['pending'], 'enter_fight')
        self.assertNotIn('done_since', s)
        resume_after_vision(s, 25)
        self.assertEqual(s['sent'], 20)
        self.assertNotIn('warning', s)
        self.assertNotIn('vision_wait_since', s)


if __name__ == '__main__':
    unittest.main(verbosity=1)
