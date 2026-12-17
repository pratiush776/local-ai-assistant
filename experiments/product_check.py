"""Exercise installed Splash engines in a *disposable* Ren demo on port 8094.

Start .venv/bin/python -IBu experiments/splash_demo.py --port 8094 --no-open,
then run .venv/bin/python -Iu experiments/product_check.py. Web checks make real
public Python documentation requests. The media checks decline by default.
Pass --render to approve the selected media checks. For editing this includes
a masked two-reference render followed by a precise adjustment in the same chat.
The sample chats disappear when the demo is stopped.
"""

import argparse
import base64
import io
import json
import subprocess
import tempfile
import time
import wave
from collections import defaultdict
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from PIL import Image, ImageChops, ImageDraw, ImageStat

CHECKS = ("apps", "voice", "web", "picture", "video", "edit", "animate", "sequence")


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def read(api, path):
    return api.get(path).raise_for_status().json()


def check_profile(api):
    status = read(api, "status")
    require(status.get("demo_at"), "Refusing to run outside a demo")
    data = Path(read(api, "about")["data_folder"]).resolve()
    profile = data.parent
    require(
        data.name == "data"
        and profile.name == "profile"
        and profile.parent.name.startswith("splash-ren-")
        and (profile / ".splash-mira").is_file()
        and not (profile / "connections.json").exists()
        and not read(api, "connections")["connections"],
        "Refusing to run outside an isolated Ren profile",
    )
    require(not status["away"] and status["model"] == "ready", "Chat unavailable")


def apps(api):
    drawer = read(api, "apps")["apps"]
    expected = {"mail", "reminders", "calendar", "clock", "knowledge"}
    require(expected <= {entry["app"] for entry in drawer}, "Missing app in drawer")
    for entry in drawer:
        app = entry["app"]
        tabs = [f"?tab={tab['id']}" for tab in entry["tabs"]] or [""]
        for query in tabs:
            page = read(api, f"apps/{app}/items{query}")
            require(isinstance(page["rows"], list), f"Missing {app} list")
        print(f"PASS {app} ({len(tabs)} lists)")


def events(response, last="done"):
    result = defaultdict(list)
    name = None
    for line in response.raise_for_status().iter_lines():
        if line.startswith("event:"):
            name = line[6:].strip()
        elif line.startswith("data:"):
            result[name].append(json.loads(line[5:]))
    require(name == last and result[last], f"Missing {last} event")
    return result


def ask(api, text, *, speak=False):
    thread = "threads/" + api.post("threads").raise_for_status().json()["thread_id"]
    body = {"text": text, "client_id": uuid4().hex, "speak": speak}
    result = events(api.post(f"{thread}/messages", json=body))
    stopped = result["done"][-1]["stopped"]
    require(
        stopped == ("needs_decision" if result["decision"] else None),
        f"Unexpected chat stop: {stopped}",
    )
    return thread, result


def web(api, tool, prompt):
    _, result = ask(api, prompt)
    steps = [s["name"] for s in result["tool_result"] if s["ok"]]
    require(tool in steps, f"Expected {tool}, successful tools: {steps}")
    require(result["delta"], "No web answer")
    urls = [
        s["url"]
        for group in result["sources"]
        for s in group["sources"]
        if s["kind"] == "web" and s["url"] and s["text"]
    ]
    require(urls, "No web sources")
    if tool == "web_fetch":
        require(
            any(
                urlsplit(url).hostname in {"www.python.org", "python.org"}
                for url in urls
            ),
            "Missing Python page",
        )
    print(f"PASS {tool} ({len(urls)} sources)")


def switch(api, feature, on):
    # A reply may already be complete when Splash is still naming the chat.
    deadline = time.monotonic() + 90
    while True:
        response = api.put(f"features/{feature}", json={"on": on})
        if response.status_code != 409 or time.monotonic() >= deadline:
            result = response.raise_for_status().json()[feature]
            require(result["on"] is on, f"{feature} switch did not change")
            return
        time.sleep(1)


def wait_ready(api, voice):
    deadline = time.monotonic() + 150
    while time.monotonic() < deadline:
        status = read(api, "status")
        if not status["away"] and status["model"] == "ready":
            if not voice:
                return
            state = read(api, "voice")
            require(state["state"] != "failed", "Voice engines failed to load")
            if state["listen"] and state["speak"] and state["state"] == "ready":
                return
        time.sleep(1)
    raise RuntimeError("Engines did not return to ready")


def audio(response):
    pieces = events(response, "end")["audio"]
    require(pieces, "No audio")
    clip = io.BytesIO()
    with wave.open(clip, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(pieces[0]["sample_rate"])
        for piece in pieces:
            wav.writeframes(base64.b64decode(piece["pcm"], validate=True))
        require(wav.getnframes(), "Empty speech")
    return clip.getvalue()


def speech(api):
    wait_ready(api, True)
    preview = audio(api.post("voice/preview"))
    heard = api.post(
        "voice/transcribe", content=preview, headers={"Content-Type": "audio/wav"}
    )
    transcript = heard.raise_for_status().json()["text"].lower()
    require(
        "splash" in transcript and "talk" in transcript, "Preview was not understood"
    )
    thread, result = ask(api, "Say hello in five words.", speak=True)
    query = {"client_id": result["turn"][0]["client_id"]}
    reply = audio(api.get(f"{thread}/speech", params=query))
    api.post(f"{thread}/speech/played", params=query).raise_for_status()
    require(result["delta"], "Missing spoken answer text")
    print(f"PASS voice preview, transcription and spoken reply ({len(reply)} bytes)")


def render(api, thread, job, *, followed_by_video=False):
    kind = job["kind"]
    deadline = time.monotonic() + 1200
    progress = None
    while job["state"] in ("working", "waiting"):
        require(time.monotonic() < deadline, f"{kind} timed out")
        current = (job.get("stage", job["state"]), job["step"])
        if current != progress:
            print(f"{kind} {current[0]} {current[1]}/{job['steps']}")
            progress = current
        time.sleep(2)
        try:
            job = read(api, f"jobs/{job['id']}")
        except httpx.TransportError:
            # A long video step can outlast a keep-alive connection. Poll the
            # same job again within the original deadline, never resubmit it.
            if time.monotonic() >= deadline:
                raise
            print(f"Retrying {kind} progress")
    require(job["state"] == "done", job["error"] or f"{kind} job did not finish")
    if not followed_by_video:
        wait_ready(api, read(api, "features")["voice"]["on"])
    item = job["attachment"]
    require(
        item in read(api, thread)["turns"][-1]["reply_attachments"],
        "Attachment missing from reopened chat",
    )
    response = api.get(f"{thread}/attachments/{item['id']}").raise_for_status()
    data = response.content
    require(
        response.headers["content-type"] == item["media_type"], "Wrong attachment type"
    )
    if kind == "video":
        require(job["length_s"] == 4 and data[4:8] == b"ftyp", "Expected 4s MP4")
    else:
        require(data.startswith(b"\x89PNG\r\n\x1a\n"), "Expected PNG")
    print(
        f"PASS {kind} rendered and reopened ({len(data)} bytes, {job['steps']} steps, {job['elapsed_s']}s)"
    )
    return data


def media(api, kind, approve):
    task = (
        "Draw a small picture at quick quality"
        if kind == "picture"
        else "Make a 4-second video"
    )
    thread, result = ask(
        api, f"{task} of a blue paper boat floating on a calm pond at dawn."
    )
    require(
        len(result["decision"]) == 1 and not result["job"], "Expected one approval card"
    )
    card = result["decision"][0]
    require(card["kind"] == kind, f"Unexpected approval type for {kind}")
    rows = {row["label"]: row["value"] for row in card["rows"]}
    subject = rows[kind.capitalize()].lower()
    require("blue" in subject and "boat" in subject, "Unexpected subject")
    if kind == "picture":
        require(
            rows["Size"] == "Small" and rows["Quality"] == "Quick",
            "Expected small quick draft",
        )
    else:
        require(rows["Length"] == "4 seconds", "Expected 4 seconds")
    answer = "yes" if approve else "no"
    path = f"{thread}/decisions/{card['request_id']}"
    reply = events(api.post(path, json={"answer": answer}))
    outcome = reply["outcome"][0]["outcome"]
    if approve:
        require(outcome == "done" and len(reply["job"]) == 1, "Job did not start")
        render(api, thread, reply["job"][0])
    else:
        require(outcome == "declined" and not reply["job"], "Unexpected job")
        print(f"PASS {kind} approval and decline (render skipped)")


def edit(api, approve):
    """User-created fixtures only. Verify the real installed worker and chat history."""
    thread = "threads/" + api.post("threads").raise_for_status().json()["thread_id"]
    source = Image.new("RGB", (640, 448), "#f3f0e8")
    draw = ImageDraw.Draw(source)
    draw.ellipse((196, 94, 444, 360), fill="#e53026")
    draw.ellipse((320, 55, 405, 90), fill="#136845")
    reference = Image.new("RGB", (384, 384), "#226bbe")
    ids = []
    for image in (source, reference):
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        result = api.post(
            f"{thread}/attachments",
            content=buffer.getvalue(),
            headers={"Content-Type": "image/png"},
        )
        ids.append(result.raise_for_status().json()["id"])

    def submit(text, expected, **extra):
        request = {"client_id": uuid4().hex, "text": text, **extra}
        turn = events(api.post(f"{thread}/messages", json=request))
        require(len(turn["decision"]) == 1 and not turn["job"], "Missing edit approval")
        card = turn["decision"][0]
        require(card.get("source_ids") == expected, "Incorrect approval sources")
        response = events(
            api.post(
                f"{thread}/decisions/{card['request_id']}",
                json={"answer": "yes" if approve else "no"},
            )
        )
        if not approve:
            require(
                not response["job"] and response["outcome"][0]["outcome"] == "declined",
                "Edit started",
            )
            print("PASS edit approval and decline")
            return
        [job] = response["job"]
        require(job.get("source_ids") == expected, "Wrong source version")
        render(api, thread, job)
        return read(api, f"jobs/{job['id']}")["attachment"]["id"]

    def get_image(key):
        data = api.get(f"{thread}/attachments/{key}").raise_for_status().content
        return Image.open(io.BytesIO(data)).convert("RGB")

    version = submit(
        "Change the red circle in image 1 to the blue color in image 2.",
        ids,
        attachments=ids,
        edit=True,
        region=[0.25, 0, 0.75, 1],
    )
    if approve:
        edited = get_image(version)
        require(
            edited.size == source.size and edited.tobytes() != source.tobytes(),
            "No change",
        )
        for box in ((0, 0, 160, 448), (480, 0, 640, 448)):
            require(
                edited.crop(box).tobytes() == source.crop(box).tobytes(),
                "Unselected pixels changed",
            )
        rotated = submit("Rotate it 90 degrees clockwise", [version])
        require(
            get_image(rotated).tobytes()
            == edited.transpose(Image.Transpose.ROTATE_270).tobytes(),
            "Rotation failed",
        )
        require(get_image(ids[0]).tobytes() == source.tobytes(), "Original changed")
        print("PASS two references, region protection, original and follow-up")


def animate(api, approve):
    """Check the first frame comes from the chosen version, even after a chat reload."""
    thread = "threads/" + api.post("threads").raise_for_status().json()["thread_id"]
    image = Image.new("RGB", (512, 320), "#256bcc")
    ImageDraw.Draw(image).rectangle((0, 0, 255, 319), fill="#e33120")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    source = (
        api.post(
            f"{thread}/attachments",
            content=buffer.getvalue(),
            headers={"Content-Type": "image/png"},
        )
        .raise_for_status()
        .json()["id"]
    )

    def decide(text, expected, kind, yes, **extra):
        turn = events(
            api.post(
                f"{thread}/messages",
                json={"text": text, "client_id": uuid4().hex, **extra},
            )
        )
        [card] = turn["decision"]
        require(
            card["kind"] == kind and card["source_ids"] == [expected], "Wrong source"
        )
        require(not turn["job"], "Started before approval")
        response = events(
            api.post(
                f"{thread}/decisions/{card['request_id']}",
                json={"answer": "yes" if yes else "no"},
            )
        )
        if not yes:
            require(
                not response["job"] and response["outcome"][0]["outcome"] == "declined",
                "Unexpected render",
            )
            return
        [job] = response["job"]
        require(job.get("source_ids") == [expected], "Source lost after approval")
        render(api, thread, job)
        return read(api, f"jobs/{job['id']}")["attachment"]["id"]

    decide("Slowly zoom in", source, "video", False, animate=True, attachments=[source])
    print("PASS first-frame approval and decline on an upload")
    if not approve:
        return
    version = decide(
        "Flip horizontally", source, "picture", True, edit=True, attachments=[source]
    )
    clip = decide(
        "Animate this picture for 4 seconds with a gentle camera push in.",
        version,
        "video",
        True,
    )
    data = api.get(f"{thread}/attachments/{clip}").raise_for_status().content
    check_first_frame(data)
    print("PASS edited picture to video, decoded first frame and restored chat")


def sequence(api, approve):
    thread, result = ask(
        api,
        "Generate a picture of a blue paper boat on a pond at sunrise, "
        "then animate it for 4 seconds with a gentle breeze, ripples and soft birdsong.",
    )
    [card] = result["decision"]
    rows = {row["label"]: row["value"] for row in card["rows"]}
    require(
        not result["job"]
        and "boat" in rows["Picture"]
        and "ripples" in rows["Motion"]
        and rows["Length"] == "4 seconds",
        "Missing joint review",
    )
    require(
        read(api, thread)["turns"][-1]["stopped"] == "needs_decision", "Lost decision"
    )
    reply = events(
        api.post(
            f"{thread}/decisions/{card['request_id']}",
            json={"answer": "yes" if approve else "no"},
        )
    )
    require(not reply["decision"], "Unexpected second approval")
    if not approve:
        require(
            not reply["job"] and not read(api, thread)["turns"][-1]["jobs"],
            "Started a job",
        )
        print("PASS declined both stages")
        return
    still, movie = reply["job"]
    require(movie["source_job_id"] == still["id"], "Video is not linked to picture")
    photo = render(api, thread, still, followed_by_video=True)
    clip = render(api, thread, movie)
    saved = read(api, thread)["turns"][-1]
    first, second = saved["jobs"]
    require(
        second["source_ids"] == [first["attachment"]["id"]], "Different first frame"
    )
    require(
        saved["reply_attachments"] == [first["attachment"], second["attachment"]],
        "Lost result",
    )
    expected = Image.open(io.BytesIO(photo)).convert("RGB").resize((32, 32))
    difference = ImageChops.difference(expected, decode_first_frame(clip, (32, 32)))
    error = sum(ImageStat.Stat(difference).mean) / 3
    require(error < 35, "Opening frame diverged from the generated still")
    print(f"PASS picture to video in one turn, mean first-frame RGB error {error:.1f}")


def decode_first_frame(data, size):
    # The MP4 index can follow the media. FFmpeg needs a seekable source.
    with tempfile.NamedTemporaryFile(suffix=".mp4") as movie:
        movie.write(data)
        movie.flush()
        pixels = subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-i",
                movie.name,
                "-frames:v",
                "1",
                "-vf",
                f"scale={size[0]}:{size[1]}",
                "-pix_fmt",
                "rgb24",
                "-f",
                "rawvideo",
                "pipe:1",
            ],
            check=True,
            capture_output=True,
            timeout=20,
        ).stdout
    return Image.frombytes("RGB", size, pixels)


def check_first_frame(data):
    frame = decode_first_frame(data, (32, 20))
    left, right = frame.getpixel((8, 10)), frame.getpixel((24, 10))
    require(
        left[2] > left[0] and right[0] > right[2],
        "First frame does not follow the flipped version",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, choices=(8092, 8094), default=8094)
    parser.add_argument("--render", action="store_true", help="Run selected media jobs")
    parser.add_argument("--checks", nargs="+", choices=CHECKS, default=CHECKS)
    args = parser.parse_args()
    with httpx.Client(
        base_url=f"http://127.0.0.1:{args.port}/v0/", trust_env=False, timeout=180
    ) as api:
        check_profile(api)
        if "apps" in args.checks:
            apps(api)
        original = read(api, "features")
        changed = []
        try:
            for check, feature in [("voice", "voice"), ("picture", "pictures")]:
                if check in args.checks or (
                    check == "picture"
                    and {"edit", "animate", "sequence"}.intersection(args.checks)
                ):
                    require(original[feature]["installed"], f"{feature} not installed")
                    if not original[feature]["on"]:
                        switch(api, feature, True)
                        changed.append(feature)
            if "voice" in args.checks:
                speech(api)
            if "web" in args.checks:
                web(api, "web_search", "Search the web for Python documentation")
                web(
                    api,
                    "web_fetch",
                    "Open https://www.python.org/ and tell me how the page describes Python.",
                )
            for kind in ("picture", "video"):
                if kind in args.checks:
                    media(api, kind, args.render)
            if "edit" in args.checks:
                if read(api, "features")["pictures"].get("editing"):
                    edit(api, args.render)
                elif args.checks != CHECKS:
                    raise RuntimeError("Generative editing weights unavailable")
                else:
                    print("SKIP generative editing weights unavailable")
            if "animate" in args.checks:
                animate(api, args.render)
            if "sequence" in args.checks:
                sequence(api, args.render)
        finally:
            for feature in reversed(changed):
                switch(api, feature, False)


if __name__ == "__main__":
    main()
