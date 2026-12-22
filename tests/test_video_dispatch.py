import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from core import video_qos
from core.chat import video
from core.config import BotSettings


class VideoDispatchTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.settings = BotSettings(
            env_file="", bot_instance_name="test", discord_bot_token="",
            gemini_api_key="", target_channel_id=1, primary_model="local-vision",
            enable_safety_guardrail=False, enforce_traditional_chinese=False,
        )
        self.send = AsyncMock()
        self.attachment = SimpleNamespace(
            id=1, size=4, filename="clip.mp4", content_type="video/mp4",
            read=AsyncMock(return_value=b"clip"),
        )
        self.message = SimpleNamespace(
            clean_content="看這段", attachments=[self.attachment],
            author=SimpleNamespace(id=101), channel=SimpleNamespace(id=102),
        )
        self.profile = self._mock(
            video, "resolve_model_profile",
            return_value=SimpleNamespace(backend="openai_compat", supports_vision=True, model="local-vision"),
        )
        self.idle = self._mock(video_qos, "_workstation_idle", return_value=True)
        self.probe = self._mock(video.video_frames, "probe_duration", return_value=4)
        self.sample = self._mock(video.video_frames, "sample_video", return_value=[(0, b"frame")])
        self._mock(video.video_frames, "make_sheets", return_value=[b"sheet"])
        self.generate = self._mock(
            video, "generate_with_fallback", return_value=(SimpleNamespace(text="畫面有變化"), "local-vision"),
        )
        self.download = self._mock(video.youtube_clip, "download_clip", return_value=b"clip")
        self.metadata = self._mock(video.video_engine, "fetch_youtube_video_info", return_value={
            "success": True, "duration_sec": 60, "is_live": False,
            "title": "比賽 @everyone https://example.invalid/", "description": "精彩片段",
        })
        self.addAsyncCleanup(video.video_queue().close)

    def _mock(self, target, attribute, **kwargs):
        patcher = patch.object(target, attribute, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    async def _dispatch(self, **kwargs):
        return await video.handle_local_video(self.message, self.settings, self.send, **kwargs)

    def _youtube(self):
        self.message.attachments = []
        self.message.clean_content = "看看 https://youtu.be/dQw4w9WgXcQ"

    async def _join_background(self):
        await asyncio.wait_for(asyncio.gather(*video.video_queue().tasks), 3)

    async def test_native_and_nonvision_backends_leave_video_for_normal_pipeline(self):
        for backend, supports_vision in [("gemini", True), ("openai_compat", False)]:
            with self.subTest(backend=backend, supports_vision=supports_vision):
                self.profile.return_value = SimpleNamespace(backend=backend, supports_vision=supports_vision)
                self.assertFalse(await self._dispatch())
        self.settings.enable_local_video = False
        self.profile.reset_mock()
        self.assertFalse(await self._dispatch())
        self.profile.assert_not_called()
        self.send.assert_not_awaited()
        self.attachment.read.assert_not_awaited()

    async def test_short_upload_sends_jpeg_parts_to_primary_without_tools(self):
        self.assertTrue(await self._dispatch(japanese=True))
        self.send.assert_awaited_once_with("畫面有變化")
        args = self.generate.await_args.kwargs
        self.assertEqual(args["models_to_try"], [self.settings.primary_model])
        self.assertIsNone(args["config"].tools)
        self.assertIn("[JP]", args["config"].system_instruction)
        self.assertEqual(args["contents"][0].parts[1].inline_data.mime_type, "image/jpeg")
        self.assertEqual(args["contents"][0].parts[1].inline_data.data, b"sheet")
        self.download.assert_not_awaited()
        self.assertFalse(video.video_queue().users)

    async def test_long_youtube_previews_then_replies_and_reuses_cached_answer(self):
        self._youtube()
        self.probe.return_value = 60
        self.assertTrue(await self._dispatch())
        preview = self.send.await_args.args[0]
        self.assertIn("背景", preview)
        self.assertIn("精彩片段", preview)
        self.assertNotIn("@everyone", preview)
        self.assertNotIn("https://", preview)
        await self._join_background()
        self.assertEqual(self.send.await_args.args, ("畫面有變化",))
        self.download.assert_awaited_once()
        self.assertEqual(self.download.await_args.args, ("dQw4w9WgXcQ",))
        self.assertEqual(self.sample.await_count, 2)
        self.assertIn("畫面有變化", self.generate.await_args.kwargs["contents"][0].parts[0].text)
        self.assertTrue(await self._dispatch())
        self.assertEqual(self.send.await_args.args, ("畫面有變化",))
        self.download.assert_awaited_once()

    async def test_oversize_upload_is_rejected_before_read(self):
        self._mock(video.video_engine, "get_max_video_attachment_bytes", return_value=1024 * 1024)
        self.attachment.size = 2 * 1024 * 1024
        self.assertTrue(await self._dispatch())
        self.assertIn("不超過", self.send.await_args.args[0])
        self.attachment.read.assert_not_awaited()
        self.probe.assert_not_awaited()

    async def test_bad_upload_releases_admission_slot(self):
        self.probe.side_effect = ValueError("invalid container")
        self.assertTrue(await self._dispatch())
        self.assertIn("無法讀取", self.send.await_args.args[0])
        self.sample.assert_not_awaited()
        self.assertFalse(video.video_queue().users)

    async def test_live_youtube_is_rejected_before_download(self):
        self._youtube()
        self.metadata.return_value["is_live"] = True
        self.assertTrue(await self._dispatch())
        self.assertIn("直播", self.send.await_args.args[0])
        self.download.assert_not_awaited()

    async def test_timeout_reports_failure_and_does_not_cache(self):
        self.sample.side_effect = TimeoutError()
        self.assertTrue(await self._dispatch())
        self.assertIn("逾時", self.send.await_args.args[0])
        self.assertFalse(video.video_queue().cache)
        self.assertFalse(video.video_queue().users)

    async def test_foreground_chat_defers_short_video_inference(self):
        with video.video_queue().chatting():
            self.assertTrue(await self._dispatch())
            self.assertIn("背景", self.send.await_args.args[0])
            await asyncio.sleep(0)
            self.generate.assert_not_awaited()
        await self._join_background()
        self.generate.assert_awaited_once()
        self.assertEqual(self.send.await_args.args, ("畫面有變化",))

    async def test_unavailable_local_inference_returns_friendly_message(self):
        self.generate.side_effect = RuntimeError("backend unavailable")
        self.assertTrue(await self._dispatch())
        self.assertIn("沒能讀取", self.send.await_args.args[0])
        self.assertFalse(video.video_queue().cache)

    async def test_named_time_and_score_focus(self):
        self.probe.return_value = 120
        for text, bounds in (("看一下 01:05", (60, 72)), ("結算分數", (100, 120))):
            self.message.clean_content = text
            await self._dispatch()
            await self._join_background()
            args = self.sample.await_args.kwargs
            self.assertEqual((args["start"], args["end"]), bounds)

    async def test_busy_and_full_queue_reject_before_read(self):
        q = video.video_queue()
        for users in ({101}, {1, 2, 3, 4}):
            q.users = users
            self.assertTrue(await self._dispatch())
            self.attachment.read.assert_not_awaited()
            self.assertIn("稍後", self.send.await_args.args[0])

    async def test_batched_video_yields_between_requests(self):
        q = video.video_queue()
        self.probe.return_value = 60
        running, release = asyncio.Event(), asyncio.Event()

        async def generate(**kwargs):
            running.set()
            await release.wait()
            return SimpleNamespace(text="ok"), "local-vision"

        self.generate.side_effect = generate
        await self._dispatch()
        await asyncio.wait_for(running.wait(), timeout=2)
        with q.chatting():
            release.set()
            await asyncio.sleep(0.05)
            self.assertEqual(self.generate.await_count, 1)
        await self._join_background()
        self.assertEqual(self.generate.await_count, 2)

    async def test_budget(self):
        self.assertEqual(video._sampling_plan(20, 8192, False), (1, 27))
        self.assertEqual(video._sampling_plan(90, 4096, False), (3, 6))
        self.assertEqual(video._sampling_plan(90, 8192, True), (3, 6))

    async def test_glimmer_uses_individual_images_and_timestamps(self):
        self.profile.return_value.model = "muse-glimmer-1.5-30b-int4"
        self.sample.return_value = [(0.0, b"a"), (2.75, b"b")]
        await self._dispatch()
        args = self.generate.await_args.kwargs
        self.assertTrue(args["video_inference"])
        parts = args["contents"][0].parts
        self.assertIn("0.00, 2.75", parts[0].text)
        self.assertEqual([p.inline_data.data for p in parts[1:]], [b"a", b"b"])

    async def _open_panel(self, view, user_id):
        click = SimpleNamespace(user=SimpleNamespace(id=user_id), client=None,
                                response=SimpleNamespace(send_message=AsyncMock(), edit_message=AsyncMock()))
        await view.status.callback(click)
        call = click.response.send_message.await_args
        self.assertTrue(call.kwargs["ephemeral"])
        self.assertNotIn("tokens", call.args[0])
        for field in ("已完成", "影格", "秒", view.progress.phase):
            self.assertIn(field, call.args[0])
        return click, call.kwargs["view"]

    async def test_progress_private_permissions_cancel_and_expiry(self):
        self.probe.return_value = 60
        self.settings.bot_owner_ids = (999,)
        self.send.return_value = SimpleNamespace(edit=AsyncMock())
        with video.video_queue().chatting():
            await self._dispatch()
            view = self.send.await_args.kwargs["view"]
            self.assertEqual([b.label for b in view.children], ["查看進度"])
            click, public = await self._open_panel(view, 100)
            self.assertEqual([b.label for b in public.children], ["重新整理"])
            with patch("core.access_control.reject_if_blacklisted_interaction", return_value=True):
                self.assertFalse(await view.interaction_check(click))
                self.assertFalse(await public.interaction_check(click))
            await public.details.callback(click)
            self.assertIn("僅限", click.response.send_message.await_args.args[0])
            await public.cancel.callback(click)
            self.assertIn("只有", click.response.send_message.await_args.args[0])
            self.assertFalse(view.task.cancelling())
            click, owner = await self._open_panel(view, 999)
            self.assertEqual({b.label for b in owner.children}, {"重新整理", "詳細診斷", "取消分析"})
            await owner.details.callback(click)
            self.assertIn("tokens", click.response.send_message.await_args.args[0])
            self.assertTrue(click.response.send_message.await_args.kwargs["ephemeral"])
            click, panel = await self._open_panel(view, self.message.author.id)
            self.assertEqual({b.label for b in panel.children}, {"重新整理", "取消分析"})
            await panel.cancel.callback(click)
            await asyncio.gather(*video.video_queue().tasks, return_exceptions=True)
            self.assertEqual(view.progress.phase, "已取消")
            self.assertTrue(panel.cancel.disabled)
            self.assertFalse(video.video_queue().users)
            self.assertFalse(video.video_queue().cache)
            self.generate.assert_not_awaited()
            self.send.assert_awaited_once()
            await view.on_timeout()
            self.send.return_value.edit.assert_awaited_with(view=None)

    async def test_progress_completed_batches_and_old_panel(self):
        self.probe.return_value = 60
        with video.video_queue().chatting():
            await self._dispatch()
            view = self.send.await_args.kwargs["view"]
            click, panel = await self._open_panel(view, self.message.author.id)
        await self._join_background()
        await panel.cancel.callback(click)
        self.assertFalse(view.task.cancelled())
        self.assertEqual(view.progress.phase, "分析完成")
        await panel.refresh.callback(click)
        content = click.response.edit_message.await_args.kwargs["content"]
        self.assertIn("已完成 2/2 批", content)
        self.assertIn("已送出 2 個影格", content)
        self.assertTrue(panel.cancel.disabled)
        _, latest = await self._open_panel(view, self.message.author.id)
        self.assertTrue(latest.cancel.disabled)

    async def test_no_metrics_limits_total_sampling_and_never_falls_back(self):
        self.probe.return_value = 120
        self.idle.return_value = None
        await self._dispatch()
        await self._join_background()
        self.sample.assert_awaited_once_with(b"clip", max_frames=6, start=0.0, end=120.0)
        self.generate.assert_awaited_once()
        args = self.generate.await_args.kwargs
        self.assertIs(args["background_profile"], self.profile.return_value)
        self.assertFalse(args["use_cooldown"])
        self.assertIsNone(args.get("final_fallback_model"))

    async def test_busy_external_client_blocks_next_batch_until_cancelled(self):
        self.probe.return_value = 60
        busy = asyncio.Event()

        async def load(*args):
            if self.generate.await_count:
                busy.set()
                return False
            return True

        self.idle.side_effect = load
        await self._dispatch()
        view = self.send.await_args.kwargs["view"]
        await asyncio.wait_for(busy.wait(), 2)
        self.generate.assert_awaited_once()
        self.assertIn("等待", view.progress.phase)
        self.settings.bot_owner_ids = (999,)
        click, panel = await self._open_panel(view, 999)
        self.assertEqual(view.progress.completed, 1)
        await panel.cancel.callback(click)
        await asyncio.gather(*video.video_queue().tasks, return_exceptions=True)
        self.generate.assert_awaited_once()
        self.assertFalse(video.video_queue().inference.locked())

    async def test_manual_pause_before_read_and_while_probing(self):
        q = video.video_queue()
        q.set_paused(True)
        await self._dispatch()
        self.attachment.read.assert_not_awaited()
        q.set_paused(False)

        async def pause(*args):
            q.set_paused(True)
            return True

        self.idle.side_effect = pause
        await self._dispatch()
        self.generate.assert_not_awaited()
        self.assertFalse(q.users)
        self.assertFalse(q.cache)
