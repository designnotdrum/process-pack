"""Where rented machines come from. Each provider is one class with these methods:

    create(seconds, options, template)  starts a machine that stops by itself after `seconds`, from a template or
                                        from nothing. Returns its id at once, before the machine is ready
    reach(id)                           waits until the machine takes commands
    command(id, script, port)           the local command line that runs a bash script there. With a port,
                                        that port on the machine leads to the same port here
    stop(id)                            stops it and waits until its disk is saved, for a template
    delete(id)                          returns only when the provider has taken the deletion, or the machine is gone

A provider raises Refused, with a reason that fits on one line. It never prints or stores its key.
"""
import json
import subprocess
import time
import urllib.error
import urllib.request
import uuid


class Refused(Exception):
    def __init__(self, text, status=0, code=""):
        super().__init__(text)
        self.status, self.code = status, code


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would carry the key to another address."""
    def redirect_request(self, *_):
        return None


OPENER = urllib.request.build_opener(NoRedirect)


class Boat:
    """https://boat.dev. Written from its public documentation, https://docs.boat.dev."""
    API = "https://boat.dev/api/v1"
    LONGEST = 6 * 3600
    TRY_AGAIN = (409, 429, 502, 503, 504)

    def __init__(self, key, folder):
        self.key, self.folder, self.rows = key, folder, {}
        folder.mkdir(parents=True, exist_ok=True)

    def call(self, method, path, body=None, headers=None, tries=6):
        data = None if body is None else json.dumps(body).encode()
        every = {"Authorization": f"Bearer {self.key}", "Content-Type": "application/json", "User-Agent": "slice-workers",
                 **({"Idempotency-Key": str(uuid.uuid4())} if method == "POST" else {}), **(headers or {})}
        for left in reversed(range(tries)):
            wait = 5
            try:
                with OPENER.open(urllib.request.Request(self.API + path, data, every, method=method), timeout=60) as answer:
                    return json.loads(answer.read() or b"{}")
            except urllib.error.HTTPError as error:
                try:
                    said = json.loads(error.read())
                except ValueError:
                    said = {}
                said = said if isinstance(said, dict) else {}
                inner = said["error"] if isinstance(said.get("error"), dict) else said
                code = str(inner.get("code") or said.get("error") or "")
                no = Refused(f"boat.dev says {error.code} {code} {inner.get('message') or ''}".strip()[:300], error.code, code)
                again = error.code in self.TRY_AGAIN and code != "limit_reached"
                if error.code == 409:
                    again = code in ("idempotency_in_progress", "sandbox_starting")
                if not again or not left:
                    raise no from None
                wait = inner.get("retryAfterSeconds") or said.get("retryAfterSeconds") or wait
            except (OSError, ValueError) as error:
                if not left:
                    raise Refused(f"boat.dev doesn't answer: {error}") from None
            time.sleep(min(float(wait), 60))

    def create(self, seconds, options, template=None):
        if seconds > self.LONGEST:
            raise Refused(f"boat.dev keeps a machine {self.LONGEST // 3600} hours at most")
        body = {"type": "default", "noEnv": True, "monitoring": False, **options, "ttlSeconds": int(seconds)}
        answer = self.call("POST", f"/sandboxes/{template}/fork" if template else "/sandboxes", body)
        made = answer.get("id") or (answer.get("sandbox") or {}).get("id")
        if not made:
            raise Refused("boat.dev started a machine and named no id. Look at its dashboard")
        return made

    def wait(self, id_, wanted, seconds):
        end = time.monotonic() + seconds
        while True:
            state = self.call("GET", f"/sandboxes/{id_}")["sandbox"]["state"]
            if state in wanted:
                return
            if state == "error" or time.monotonic() > end:
                raise Refused(f"the machine is {state} and not {wanted[0]}")
            time.sleep(3)

    def key_file(self):
        """An SSH key for these machines alone. Only its public half goes there."""
        path = self.folder / "ssh_key"
        if not path.exists():
            made = subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "slice", "-f", str(path)],
                                  stdin=subprocess.DEVNULL, capture_output=True, text=True)
            if not path.exists():
                raise Refused(f"no SSH key: {made.stderr.strip()[:200]}")
        return path

    def reach(self, id_):
        self.wait(id_, ("ready", "idle", "running"), 300)
        key = self.key_file()
        answer = self.call("POST", f"/sandboxes/{id_}/sshkey", {"key": key.with_suffix(".pub").read_text().strip()})
        host, port = answer.get("machineIp"), "22"
        if answer.get("sshEndpoint"):
            host, port = answer["sshEndpoint"].rsplit(":", 1)
        known = self.folder / f"known_{id_}"
        known.write_text(f"{id_} {answer['hostKey']}\n")
        self.rows[id_] = ["ssh", "-p", str(port), "-i", str(key), "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes",
                          "-o", "StrictHostKeyChecking=yes", "-o", f"UserKnownHostsFile={known}", "-o", f"HostKeyAlias={id_}",
                          "-o", "ConnectTimeout=15", "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=8",
                          f"{answer.get('sshUser') or 'user'}@{host}"]
        for _ in range(12):
            tried = subprocess.run(self.command(id_, "true"), stdin=subprocess.DEVNULL, capture_output=True, text=True)
            if tried.returncode == 0:
                return
            time.sleep(3)
        raise Refused(f"no SSH to the machine: {tried.stderr.strip()[-200:]}")

    def command(self, id_, script, port=None):
        line = self.rows[id_]
        there = ["-o", "ExitOnForwardFailure=yes", "-R", f"127.0.0.1:{port}:127.0.0.1:{port}"] if port else []
        return [line[0], *there, *line[1:], "bash -c " + "'" + script.replace("'", "'\\''") + "'"]

    def stop(self, id_):
        self.call("POST", f"/sandboxes/{id_}/stop", {})
        self.wait(id_, ("archived",), 900)

    def delete(self, id_):
        try:
            self.call("DELETE", f"/sandboxes/{id_}", headers={"X-Ascii-Confirm-Delete": id_})
        except Refused as no:
            if no.status != 404:
                raise
        (self.folder / f"known_{id_}").unlink(missing_ok=True)


PROVIDERS = {"boat": Boat}
