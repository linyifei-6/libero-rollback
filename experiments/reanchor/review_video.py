"""Evaluation-only recording of real observations and controller events."""
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
import numpy as np


class ReviewVideo:
    fps = 20
    segment_frames = 80

    def __init__(self, directory, case, instruction):
        from libero_rollback.runtime.video import _PyAvWriter

        self.writer_type = _PyAvWriter
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.case, self.instruction = case, instruction
        self.font = ImageFont.truetype("DejaVuSans.ttf", 15)
        self.full = self._open("full")
        self.segment = None
        self.frames = 0
        self.events = []
        self.key_events = []
        self.journal = (self.directory / "events.jsonl").open("x", buffering=1)
        self.last_step = None
        self.injection_announced = False

    def _open(self, stem):
        return self.writer_type(self.directory / (stem + ".writing.mp4"), self.fps, 640, 448)

    def _finish(self, writer, stem):
        writer.close()
        (self.directory / (stem + ".writing.mp4")).replace(self.directory / (stem + ".mp4"))

    def event(self, event):
        row = dict(event, video_frame=self.frames)
        self.journal.write(json.dumps(row, ensure_ascii=False) + "\n")
        name = event["event"]
        if name in {"abstention", "inference", "observation"}:
            return
        if name == "visual_check":
            detail = f"{event.get('mode')} / {event.get('decision')} / {event.get('entity')}"
        else:
            detail = str(event.get("candidate") or event.get("relation") or event.get("reason") or "")
        line = f"{event['step']}  {name}  {detail}"
        if name in {"suspected_rollback", "selected", "anchor_verified", "handoff"}:
            self.key_events.append(line)
            self.key_events = self.key_events[-2:]
        else:
            self.events.append(line)
            self.events = self.events[-2:]

    def observe(self, step, obs, injected=False):
        canvas = Image.new("RGB", (640, 448), "#15212a")
        draw = ImageDraw.Draw(canvas)
        for x, key in ((0,"agentview_image"), (320,"robot0_eye_in_hand_image")):
            view = Image.fromarray(np.asarray(obs[key])[::-1, ::-1])
            canvas.paste(view.resize((320,320), Image.Resampling.BILINEAR), (x,40))
        draw.text((7,0), self.case, font=self.font, fill="white")
        draw.text((7,19), f"Step {step}  |  Fixed camera", font=self.font, fill="#b5d5e1")
        draw.text((326,19), "Wrist camera", font=self.font, fill="#b5d5e1")
        if injected:
            if not self.injection_announced:
                self.event(dict(step=step,event="injection (evaluator)"))
                self.injection_announced = True
            draw.rectangle((1,40,638,359), outline="#ff624e", width=4)
        draw.text((7,362), self.instruction[:77], font=self.font, fill="white")
        draw.text((7,380), self.instruction[77:154], font=self.font, fill="white")
        display_events = self.key_events or self.events
        for i, line in enumerate(display_events):
            draw.text((7,399+21*i), line[:88], font=self.font, fill="#ffdc8a")
        pixels = np.asarray(canvas)
        if self.segment is None:
            self.stem = f"part-{self.frames//self.segment_frames+1:03d}"
            self.segment = self._open(self.stem)
        self.segment.append_data(pixels)
        self.full.append_data(pixels)
        self.frames += 1
        if self.frames % self.segment_frames == 0:
            self._finish(self.segment,self.stem)
            self.segment = None
        self.last_step = step

    def close(self, status):
        if self.segment is not None:
            self._finish(self.segment,self.stem)
        self._finish(self.full,"full")
        self.journal.close()
        (self.directory/"recording.json").write_text(json.dumps(dict(status=status,frames=self.frames,
                 last_step=self.last_step,fps=self.fps,case=self.case,instruction=self.instruction)))
