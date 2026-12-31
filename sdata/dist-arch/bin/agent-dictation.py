#!/usr/bin/env python3
"""Keep the local Codex speech model warm and capture only while Super+Space is held."""

import json
import os
import socket
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from faster_whisper import WhisperModel


MIC = "alsa_input.usb-Razer_Inc._Razer_Seiren_V3_Mini-00.mono-fallback"
RATE = 16000
SOCKET = Path(os.environ["XDG_RUNTIME_DIR"]) / "agent-dictation.sock"


def foreground_agent(kitty_pid):
    # Titles change with each conversation. Match the foreground process group
    # of each Kitty child PTY, and skip ambiguous windows with multiple agents.
    pending = [kitty_pid]
    agents = []
    while pending:
        pid = pending.pop()
        try:
            proc = Path("/proc") / str(pid)
            children = (proc / "task" / str(pid) / "children").read_text()
            pending.extend(map(int, children.split()))
            if (proc / "comm").read_text().strip() != "codex":
                continue
            fields = (proc / "stat").read_text().rsplit(")", 1)[1].split()
            if fields[4] != "0" and fields[2] == fields[5]:
                agents.append((pid, fields[19]))
        except (OSError, IndexError):
            continue
    return agents[0] if len(agents) == 1 else None


def focused_kitty():
    window = json.loads(subprocess.check_output(["hyprctl", "activewindow", "-j"], timeout=1))
    if window.get("class", "").lower() == "kitty":
        return window["pid"], window["address"]


def transcribe(model, audio):
    if len(audio) < RATE // 4:
        return ""
    segments, _ = model.transcribe(
        audio, language="en", beam_size=1, vad_filter=True,
        condition_on_previous_text=False, without_timestamps=True,
    )
    text = " ".join(segment.text for segment in segments)
    return " ".join("".join(c for c in text if c.isprintable() or c.isspace()).split())


def insert(model, target, agent, audio):
    try:
        text = transcribe(model, audio)
        if text and focused_kitty() == target and foreground_agent(target[0]) == agent:
            # Stdin keeps the draft out of argv. Never send Return or change the clipboard.
            subprocess.run(["wtype", "-"], input=text, text=True, check=True, timeout=5)
    except Exception as error:
        print(f"Dictation failed: {error}", flush=True)


def record(kitty_pid):
    agent = foreground_agent(kitty_pid)
    if not agent:
        return None
    target = focused_kitty()
    if not target or target[0] != kitty_pid:
        return None
    # A memory-only file avoids pipe backpressure during a long hold.
    buffer = os.fdopen(os.memfd_create("dictation"), "w+b")
    recorder = subprocess.Popen([
        "parec", "--raw", "--device=" + MIC, "--client-name=Agent dictation",
        "--rate=16000", "--format=s16le", "--channels=1", "--latency-msec=20",
        "--property=node.dont-reconnect=true",
    ], stdout=buffer)
    return recorder, buffer, target, agent


def stop(recording):
    recorder, buffer, target, agent = recording
    with buffer:
        recorder.terminate()
        recorder.wait(timeout=2)
        buffer.seek(0)
        audio = np.frombuffer(buffer.read(), dtype="<i2").astype(np.float32) / 32768
    return target, agent, audio


def main():
    model = WhisperModel("base", device="cpu", compute_type="int8", cpu_threads=6)
    recording = None
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as events, ThreadPoolExecutor(1) as worker:
        SOCKET.unlink(missing_ok=True)
        events.bind(str(SOCKET))
        while True:
            events.settimeout(90 if recording else None)
            try:
                event = events.recv(32)
            except socket.timeout:
                event = b"release"
            if recording:
                draft = stop(recording)
                recording = None
                if event == b"release":
                    worker.submit(insert, model, *draft)
            if event.isdigit():
                recording = record(int(event))


if __name__ == "__main__":
    main()
