import importlib.util
import io
import os
import re
import subprocess
import sys
from pathlib import Path

import llmbroker
import pytest
from invoke import Config, Context, Program
from invoke.exceptions import Exit, UnexpectedExit
from invoke.runners import Runner

from echo_words import __version__

_SPEC = importlib.util.spec_from_file_location(
    "project_tasks",
    Path(__file__).parents[1] / "tasks.py",
)
assert _SPEC and _SPEC.loader
tasks = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = tasks
_SPEC.loader.exec_module(tasks)


@pytest.fixture(autouse=True)
def _never_read_the_operator_own_deploy_env(monkeypatch, tmp_path):
    """A developer machine has .deploy/.env and CI does not: pin every test to neither."""
    monkeypatch.delenv("ECHOWORDS_DEPLOY_HOST", raising=False)
    monkeypatch.setattr(tasks, "DEPLOY_ENV", tmp_path / "unset" / ".env")


def test_systemd_unit_has_the_required_network_gate_and_sandbox():
    unit = tasks.SYSTEMD_UNIT

    assert "After=network-online.target tailscaled.service" in unit
    assert "ExecStartPre=" in unit
    assert "tailscale ip -4" in unit
    assert "EnvironmentFile=/home/ubuntu/echo-words/.deploy/.env" in unit
    assert "ProtectSystem=strict" in unit
    assert "ReadWritePaths=/home/ubuntu/echo-words/data" in unit
    assert "MemoryHigh=600M" in unit
    assert "MemoryMax=700M" in unit
    assert "MemorySwapMax=0" in unit


def test_host_prep_provisions_swap_hardening_and_bounded_journal():
    script = tasks._host_prep_script()

    assert 'sudo fallocate -l 2G "$SWAP_PATH"' in script
    assert 'sudo swapon "$SWAP_PATH"' in script
    assert "minimum_active_kib=" in script
    assert "|| true\nsudo swapon" not in script
    assert "disable --now rpcbind rpcbind.socket" in script
    assert "PermitRootLogin no" in script
    assert "fail2ban" in script
    assert "/etc/systemd/journald.conf.d/echo-words.conf" in script
    assert "SystemMaxUse=200M" in script
    assert "MaxRetentionSec=3month" in script
    assert "/etc/sysctl.d/99-echo-words.conf" in script
    assert "vm.swappiness=10" in script
    assert script.index("vm.swappiness=10") < script.index(
        "sudo sysctl -p /etc/sysctl.d/99-echo-words.conf",
    )


def test_host_prep_keeps_the_unrotated_logs_and_the_package_cache_bounded():
    script = tasks._host_prep_script()

    assert "apt-get install -y fail2ban logrotate" in script
    assert "/etc/apt/apt.conf.d/99-echo-words-autoclean" in script
    assert 'APT::Periodic::AutocleanInterval "7";' in script
    assert "sudo apt-get clean || true" in script
    assert "sudo systemctl enable --now fail2ban logrotate.timer echo-words-tidy.timer" in script


def test_host_prep_sweeps_stray_backups_and_the_writes_a_kill_interrupts():
    script = tasks._host_prep_script()

    assert "/etc/systemd/system/echo-words-tidy.service" in script
    assert "/etc/systemd/system/echo-words-tidy.timer" in script
    assert "collection-backup-*.anki2' -mtime +30 -delete" in script
    data = tasks.REMOTE_DATA
    assert f"{data}/audio {data}/models {data}/spelling" in script
    assert f"{tasks.REMOTE_DATA}/anki/echo-words-staging" in script
    # A missing directory must not fail the unit, nor a tidy fail the pass.
    assert script.count("ExecStart=-/usr/bin/find") == 3
    assert "OnCalendar=weekly" in script
    assert "Persistent=true" in script
    assert script.index("ECHOWORDS_TIDY_TIMER_EOF") < script.index(
        "sudo systemctl daemon-reload",
    )


def test_the_health_gate_reports_what_the_data_and_the_journal_occupy():
    script = tasks._health_script()

    assert f"du -sh {tasks.REMOTE_DATA} 2>/dev/null || true" in script
    assert "sudo journalctl --disk-usage" in script
    assert script.index("curl -fsS") < script.index("du -sh")
    assert "health check failed after 30s" in script
    assert script.index("du -sh") < script.index("exit 0")


def test_host_prep_never_fails_on_the_firewall_recheck():
    script = tasks._host_prep_script()

    assert "sudo iptables -I INPUT 3 -i lo -j ACCEPT || true" in script
    assert "sudo iptables -A INPUT -j REJECT --reject-with icmp-host-prohibited || true" in script
    assert "sudo netfilter-persistent save 2>/dev/null || true" in script
    assert "iptables-persistent" not in script


def test_host_prep_enables_an_explicit_systemd_sshd_jail_without_banning_tailnet_admins():
    script = tasks._host_prep_script()

    assert "/etc/fail2ban/jail.local" in script
    assert "[sshd]" in script
    assert "enabled = true" in script
    assert "backend = systemd" in script
    assert "ignoreip = 127.0.0.1/8 ::1 100.64.0.0/10" in script
    assert "bantime = 1d" in script
    assert "bantime.increment = true" in script
    assert "bantime.factor = 2" in script
    assert "bantime.maxtime = 30d" in script
    assert "findtime = 10m" in script
    assert "maxretry = 3" in script
    assert script.index("/etc/fail2ban/jail.local") < script.index(
        "systemctl enable --now fail2ban",
    )


def test_documented_keys_follow_the_installed_free_preset(tmp_path):
    # `llmbroker env freetier` fetches the preset over the network. In a home with no
    # synced copy this reads the one the locked llmbroker ships, so an upgrade that
    # changes the pool is caught here.
    pool = llmbroker.curated_pool(home=tmp_path)
    pool_refs = {config.api_key_ref for config in pool.configs}
    expected = pool_refs | {"OPENAI_API_KEY"}
    # The help is prose around one markdown link, the signup page.
    links = {ref: re.findall(r"\]\((https://[^\s)]+)\)", pool.keys[ref].help) for ref in pool_refs}
    assert {ref: len(found) for ref, found in links.items()} == dict.fromkeys(pool_refs, 1)
    signup_links = {link for found in links.values() for link in found}
    root = Path(__file__).parents[1]
    example = (root / ".deploy.example" / ".env").read_text()
    assert set(re.findall(r"^(\w+_API_KEY)=", example, re.MULTILINE)) == expected
    for page in ("docs/src/en/keys.md", "docs/src/ru/keys.md"):
        text = (root / page).read_text()
        assert set(re.findall(r"\b[A-Z][A-Z0-9_]*_API_KEY\b", text)) == expected, page
        assert {link for link in signup_links if link not in text} == set(), page


class _Result:
    def __init__(self, stdout="", failed=False):
        self.stdout = stdout
        self.failed = failed


@pytest.mark.parametrize(("sync", "env"), [(False, {"ECHOWORDS_ANKI_SYNC": "false"}), (True, {})])
def test_dev_keeps_the_local_collection_off_ankiweb_unless_asked(monkeypatch, tmp_path, sync, env):
    (tmp_path / "index.html").write_text("built")
    monkeypatch.setattr(tasks, "STATIC_PATH", tmp_path)
    monkeypatch.setattr(tasks, "_ensure_languages_config", lambda: None)
    runs = []

    class Recording:
        def run(self, command, **kwargs):
            runs.append((command, kwargs))

    tasks.dev.body(Recording(), port=8097, sync=sync)

    [(command, kwargs)] = runs
    assert "uvicorn echo_words.api:app" in command
    assert kwargs["env"] == env


class _Context:
    def __init__(self, outputs):
        self.outputs = iter(outputs)
        self.commands = []

    def run(self, command, **_kwargs):
        self.commands.append(command)
        return _Result(next(self.outputs))


class _FailingContext:
    def __init__(self):
        self.commands = []

    def run(self, command, **kwargs):
        self.commands.append(command)
        assert kwargs.get("warn") is True
        return _Result("", failed=True)


def test_resolve_commit_pins_the_ref_without_reading_the_local_checkout():
    commit = "a" * 40
    context = _Context([f"{commit}\n"])

    assert tasks._resolve_commit(context, "v0.1.0") == commit
    assert context.commands == ["git rev-parse --verify --end-of-options 'v0.1.0^{commit}'"]


def test_resolve_commit_deploys_a_ref_the_working_tree_is_neither_on_nor_clean_for():
    """Nothing local reaches the server, so a dirty tree on another branch is deployable."""
    commit = "a" * 40
    context = _Context([f"{commit}\n"])

    assert tasks._resolve_commit(context, "v0.1.0") == commit
    assert not any("git status" in command for command in context.commands)
    assert not any("rev-parse --verify HEAD" in command for command in context.commands)


def test_setup_runtime_data_is_the_only_root_data_ignored_by_deploy_guard(tmp_path):
    root = Path(__file__).parents[1]
    (tmp_path / ".gitignore").write_text((root / ".gitignore").read_text())
    subprocess.run(["git", "init", "--quiet"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", ".gitignore"], cwd=tmp_path, check=True)
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=echo-words tests",
            "-c",
            "user.email=tests@example.invalid",
            "commit",
            "--quiet",
            "-m",
            "initial",
        ],
        cwd=tmp_path,
        check=True,
    )

    runtime_data = tmp_path / "data"
    runtime_data.mkdir(mode=0o700)
    (runtime_data / "languages.toml").write_text("runtime configuration")
    (tmp_path / ".venv").mkdir()
    (tmp_path / ".venv" / "pyvenv.cfg").write_text("setup-created environment")
    (tmp_path / ".deploy").mkdir()
    (tmp_path / ".deploy" / ".env").write_text("setup-synced secrets")
    static = tmp_path / "_static"
    static.mkdir()
    (static / "index.html").write_text("server-side build output")
    node_modules = tmp_path / "webapp" / "node_modules"
    node_modules.mkdir(parents=True)
    (node_modules / ".package-lock.json").write_text("npm ci output")
    clean = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=normal"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
        text=True,
    )
    assert clean.stdout == ""

    nested_data = tmp_path / "fixtures" / "data"
    nested_data.mkdir(parents=True)
    (nested_data / "unexpected.toml").write_text("must not be hidden")
    (tmp_path / "unexpected.txt").write_text("must not be hidden")
    unexpected = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=normal"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
        text=True,
    )
    assert unexpected.stdout == "?? fixtures/\n?? unexpected.txt\n"


def test_deploy_builds_the_checked_out_commit_on_the_server(monkeypatch, tmp_path):
    commit = "a" * 40
    remote_scripts = []
    context = _Context([f"{commit}\n"])
    _write_deploy_env(monkeypatch, tmp_path, "ECHOWORDS_DEPLOY_HOST=ubuntu@203.0.113.10\n")

    monkeypatch.setattr(
        tasks,
        "_run_build",
        lambda _context: pytest.fail("deploy must not build the frontend locally"),
    )
    monkeypatch.setattr(tasks, "_ssh", lambda _context, script: remote_scripts.append(script))
    monkeypatch.setattr(tasks, "_sync_deploy_env", lambda _context: None)
    monkeypatch.setattr(tasks, "_upload_service", lambda _context: None)
    monkeypatch.setattr(tasks, "_health_check", lambda _context: None)
    monkeypatch.setattr(tasks, "_deploy_host", lambda: "echo-words")

    tasks.deploy.body(context, ref="main")

    checkout = remote_scripts[0]
    dirty_check = "git status --porcelain --untracked-files=normal"
    fetch = f"git -c http.version=HTTP/1.1 fetch --tags --force origin {commit}"
    assert checkout.count(dirty_check) == 2
    assert checkout.index(dirty_check) < checkout.index(fetch)
    assert checkout.index(f"git checkout --detach {commit}") < checkout.rindex(dirty_check)
    assert checkout.rindex(dirty_check) < checkout.index("uv sync --no-dev")
    assert checkout.index("uv sync --no-dev") < checkout.index("uv run --no-dev inv build-static")
    assert f'test "$(git rev-parse HEAD)" = {commit}' in checkout
    assert "git clean" not in checkout
    assert "git reset" not in checkout
    assert context.commands == ["git rev-parse --verify --end-of-options 'main^{commit}'"]


def test_readme_screenshots_are_captured_by_one_task():
    context = _Context([""])

    tasks.readme_screenshots.body(context)

    assert context.commands == ["uv run python scripts/capture_readme_screenshots.py"]


def test_a_docs_build_never_reuses_a_page_rendered_from_an_older_include(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "docs" / "src" / "en").mkdir(parents=True)
    (tmp_path / "docs" / "mkdocs.yml").write_text("docs_dir: 'src/LANGUAGE'\n")
    stale = tmp_path / "build" / "docs" / ".cache" / "page"
    stale.parent.mkdir(parents=True)
    stale.write_text("rendered from the previous include")

    with tasks.docs_rendered("en"):
        assert not stale.parent.exists()


def test_remote_deploy_fails_closed_without_deleting_data_or_secrets():
    script = tasks._remote_deploy_script("a" * 40)

    assert "Refusing to deploy over remote working-tree changes" in script
    assert "--untracked-files=normal" in script
    assert "rm " not in script
    assert "git clean" not in script
    assert f"{tasks.REMOTE_ROOT}/.deploy" not in script


def _write_deploy_env(monkeypatch, tmp_path, content: str) -> Path:
    env_file = tmp_path / ".env"
    env_file.write_text(content)
    monkeypatch.setattr(tasks, "DEPLOY_ENV", env_file)
    return env_file


def test_deploy_host_comes_from_the_deploy_env_file(monkeypatch, tmp_path):
    _write_deploy_env(
        monkeypatch,
        tmp_path,
        "ECHOWORDS_DEPLOY_HOST=ubuntu@203.0.113.10 # VM2\n",
    )

    assert tasks._deploy_host() == "ubuntu@203.0.113.10"


def test_deploy_host_env_var_overrides_the_file(monkeypatch, tmp_path):
    _write_deploy_env(monkeypatch, tmp_path, "ECHOWORDS_DEPLOY_HOST=ubuntu@203.0.113.10\n")
    monkeypatch.setenv("ECHOWORDS_DEPLOY_HOST", "ubuntu@198.51.100.7")

    assert tasks._deploy_host() == "ubuntu@198.51.100.7"


def test_deploy_host_rejects_a_missing_file_and_an_unedited_placeholder(monkeypatch, tmp_path):
    with pytest.raises(
        Exit, match=r"Missing .*\. Copy .* to it and set ECHOWORDS_DEPLOY_HOST"
    ) as missing:
        tasks._deploy_host()
    assert missing.value.code == 1

    _write_deploy_env(monkeypatch, tmp_path, "ECHOWORDS_DEPLOY_HOST=ubuntu@<PUBLIC_IP>\n")
    with pytest.raises(
        Exit, match=r"Set ECHOWORDS_DEPLOY_HOST in .* ssh destination"
    ) as placeholder:
        tasks._deploy_host()
    assert placeholder.value.code == 1


def test_ssh_leaves_this_terminal_stdin_to_the_task_that_asks_for_it(monkeypatch, tmp_path):
    """A task that asks the operator to confirm between two remote calls loses the
    typed line to the first ssh, which reads stdin it has no remote use for."""
    _write_deploy_env(monkeypatch, tmp_path, "ECHOWORDS_DEPLOY_HOST=ubuntu@203.0.113.10\n")
    commands = []

    class _Runner:
        def run(self, command, **kwargs):
            commands.append((command, kwargs))

    tasks._ssh(_Runner(), "echo hello")

    command, kwargs = commands[0]
    assert command.startswith("ssh ubuntu@203.0.113.10 ")
    assert kwargs["in_stream"] is False


def _fake_ssh(monkeypatch, tmp_path, script: str) -> Path:
    _write_deploy_env(monkeypatch, tmp_path, "ECHOWORDS_DEPLOY_HOST=ubuntu@203.0.113.10\n")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    ssh = bin_dir / "ssh"
    ssh.write_text(f'#!/bin/sh\nhere=$(dirname "$0")\n{script}')
    ssh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    # pytest's own stdin raises on a read, and a task that leaves stdin attached reads it.
    monkeypatch.setattr(sys, "stdin", io.StringIO())
    return bin_dir


def _task_context() -> Context:
    """Built as invoke's executor builds it, so the runner the namespace sets is the one used."""
    config = Config(lazy=True)
    config.load_collection(tasks.namespace.configuration())
    return Context(config=config)


# The first read ends on the first byte of "ä", as a journal line can break between two
# of the runner's reads or two ssh packets.
_SPLIT_TEXT = (
    "x" * (Runner.read_chunk_size - 1) + "ärgerlich · ljubav · Ђурђевак · здравствуй — €\n"
)


@pytest.mark.parametrize(
    ("task", "kwargs"),
    [
        (tasks.logs, {}),
        (tasks.logs, {"follow": True}),
        (tasks.status, {}),
        (tasks.healthcheck, {}),
    ],
)
def test_server_text_split_between_two_reads_prints_intact(
    monkeypatch,
    tmp_path,
    capsys,
    task,
    kwargs,
):
    data = _SPLIT_TEXT.encode()
    bin_dir = _fake_ssh(
        monkeypatch,
        tmp_path,
        'cat "$here/head"; cat "$here/tail"; cat "$here/head" >&2; cat "$here/tail" >&2\n',
    )
    (bin_dir / "head").write_bytes(data[: Runner.read_chunk_size])
    (bin_dir / "tail").write_bytes(data[Runner.read_chunk_size :])

    task.body(_task_context(), **kwargs)

    out, err = capsys.readouterr()
    assert out == _SPLIT_TEXT
    assert err == _SPLIT_TEXT


@pytest.mark.parametrize("flags", [[], ["--follow"]])
def test_inv_logs_prints_split_text_intact_as_the_operator_runs_it(monkeypatch, tmp_path, flags):
    """The CLI applies the project's invoke.yml, which reads through a pty. It runs from
    tmp_path, so the .deploy/.env it finds is this test's own."""
    data = _SPLIT_TEXT.encode()
    # The pause keeps the split where the head ends, however the pty parts its reads.
    bin_dir = _fake_ssh(monkeypatch, tmp_path, 'cat "$here/head"; sleep 0.2; cat "$here/tail"\n')
    (bin_dir / "head").write_bytes(data[: Runner.read_chunk_size])
    (bin_dir / "tail").write_bytes(data[Runner.read_chunk_size :])
    (tmp_path / ".deploy").mkdir()
    (tmp_path / ".deploy" / ".env").write_text("ECHOWORDS_DEPLOY_HOST=ubuntu@203.0.113.10\n")
    # tasks.py lists the docs languages on import, relative to the working directory.
    (tmp_path / "docs" / "src" / "en").mkdir(parents=True)
    repo = Path(__file__).parents[1]

    result = subprocess.run(
        [sys.executable, "-m", "invoke", "--search-root", str(repo), "logs", *flags],
        cwd=tmp_path,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=True,
        timeout=60,
    )

    out = result.stdout.decode()
    assert _SPLIT_TEXT.replace("\n", "\r\n") in out
    assert "\ufffd" not in out


def test_logs_follow_prints_a_line_while_ssh_still_runs(monkeypatch, tmp_path):
    """A followed journal never ends on its own, so nothing may wait for ssh to exit."""
    first, second = "Wörter: Ђурђевак\n", "здравствуй\n"
    bin_dir = _fake_ssh(
        monkeypatch,
        tmp_path,
        'cat "$here/first"\n'
        "i=0\n"
        'while [ ! -e "$here/printed" ] && [ "$i" -lt 2000 ]; do sleep 0.01; i=$((i + 1)); done\n'
        'if [ -e "$here/printed" ]; then cat "$here/second"; '
        "else echo 'the first line was not printed while ssh ran'; fi\n",
    )
    (bin_dir / "first").write_text(first)
    (bin_dir / "second").write_text(second)

    class _Terminal(io.StringIO):
        def write(self, text):
            written = super().write(text)
            if first in self.getvalue():
                (bin_dir / "printed").touch()
            return written

    terminal = _Terminal()
    monkeypatch.setattr(sys, "stdout", terminal)

    tasks.logs.body(_task_context(), follow=True)

    assert terminal.getvalue() == first + second


def test_deploy_names_a_ref_that_does_not_resolve_before_touching_the_server(monkeypatch, tmp_path):
    remote_scripts = []
    deploy_env = tmp_path / ".env"
    deploy_env.write_text("ECHOWORDS_DEPLOY_HOST=ubuntu@198.51.100.7\n")
    monkeypatch.setattr(tasks, "DEPLOY_ENV", deploy_env)
    monkeypatch.setattr(tasks, "_ssh", lambda _context, script: remote_scripts.append(script))
    monkeypatch.setattr(tasks, "_sync_deploy_env", lambda _context: pytest.fail("no upload"))
    context = _FailingContext()

    with pytest.raises(
        Exit, match=r"--ref=v1\.18\.1 does not resolve to a commit locally"
    ) as error:
        tasks.deploy.body(context, ref="v1.18.1")

    assert error.value.code == 1

    assert context.commands == ["git rev-parse --verify --end-of-options 'v1.18.1^{commit}'"]
    assert remote_scripts == []


def test_deploy_checks_the_local_secrets_before_touching_the_server(monkeypatch):
    """A missing .deploy/.env must fail before any remote command runs."""
    remote_scripts = []
    monkeypatch.setattr(tasks, "_ssh", lambda _context, script: remote_scripts.append(script))
    monkeypatch.setattr(tasks, "_resolve_commit", lambda _context, _ref: "a" * 40)

    with pytest.raises(Exit, match="Copy"):
        tasks.deploy.body(_Context([]), ref="main")

    assert remote_scripts == []


def test_deploy_requires_a_ref():
    with pytest.raises(
        Exit, match=r"--ref is required, for example: inv deploy --ref=main"
    ) as error:
        tasks.deploy.body(_Context([]), ref="")

    assert error.value.code == 1


def test_deploy_with_the_host_from_the_environment_still_needs_the_secrets_file(monkeypatch):
    monkeypatch.setenv("ECHOWORDS_DEPLOY_HOST", "ubuntu@198.51.100.7")
    monkeypatch.setattr(tasks, "_ssh", lambda _context, _script: pytest.fail("no remote call"))

    with pytest.raises(Exit, match=r"Create .*\.env from .* before deploying\.") as error:
        tasks.deploy.body(_Context([]), ref="main")

    assert error.value.code == 1


def test_sync_deploy_env_needs_the_secrets_file(monkeypatch):
    monkeypatch.setattr(tasks, "_ssh", lambda _context, _script: pytest.fail("no remote call"))

    with pytest.raises(Exit, match=r"Create .*\.env from .* before deploying\.") as error:
        tasks._sync_deploy_env(_Context([]))

    assert error.value.code == 1


def test_build_needs_the_webapp_directory(monkeypatch, tmp_path):
    monkeypatch.setattr(tasks, "WEBAPP_PATH", tmp_path / "webapp")

    with pytest.raises(Exit, match=r"Cannot build the PWA: .*webapp/ is missing\.") as error:
        tasks._run_build(_Context([]))

    assert error.value.code == 1


def test_an_operator_input_error_prints_its_message_without_a_traceback(capsys):
    program = Program(namespace=tasks.namespace)

    with pytest.raises(SystemExit) as exited:
        program.run(["inv", "deploy"])

    assert exited.value.code == 1
    err = capsys.readouterr().err
    assert err == "--ref is required, for example: inv deploy --ref=main\n"


def test_setup_does_not_move_or_restart_an_existing_deployment(monkeypatch):
    remote_scripts = []
    context = _Context([])
    monkeypatch.setattr(tasks, "_ssh", lambda _context, script: remote_scripts.append(script))
    monkeypatch.setattr(tasks, "_sync_deploy_env", lambda _context: None)
    monkeypatch.setattr(tasks, "_upload_service", lambda _context: None)
    monkeypatch.setattr(
        tasks,
        "_health_check",
        lambda _context: pytest.fail("setup must not start or health-check the service"),
    )

    tasks.setup_app.body(context)

    script = " ".join(remote_scripts)
    assert "deb.nodesource.com/setup_22.x" in script
    assert "git clone" in script
    assert "git fetch origin main" not in script
    assert "git checkout" not in script
    assert "systemctl enable echo-words" in script
    assert "systemctl enable --now echo-words" not in script
    assert "systemctl restart echo-words" not in script


def test_setup_installs_the_node_toolchain_the_server_side_build_needs(monkeypatch):
    remote_scripts = []
    monkeypatch.setattr(tasks, "_ssh", lambda _context, script: remote_scripts.append(script))
    monkeypatch.setattr(tasks, "_sync_deploy_env", lambda _context: None)
    monkeypatch.setattr(tasks, "_upload_service", lambda _context: None)

    tasks.setup_app.body(_Context([]))

    script = " ".join(remote_scripts)
    assert "node_major=$(node -v 2>/dev/null" in script
    assert "|| true)" in script
    assert 'if [ -z "$node_major" ] || [ "$node_major" -lt 22 ]' in script
    assert "sudo apt-get install -y nodejs" in script
    assert script.index("node_major=") < script.index("git clone")


def test_status_separates_process_and_cgroup_memory_measurements():
    script = tasks._status_script()

    assert script.startswith("set -euo pipefail;")
    assert "-p MemoryCurrent -p MemoryHigh -p MemoryMax" in script
    assert "-p MemoryPeak" not in script
    assert "ProcessVmRSSBytes=" in script
    assert "ProcessVmHWMBytes=" in script
    assert "VmRSS:" in script
    assert "VmHWM:" in script
    assert "--value -p ControlGroup" in script
    guard = 'if [ -z "$control_group" ] || [ "$control_group" = / ]'
    assert guard in script
    assert script.index(guard) < script.index(
        "peak_file=/sys/fs/cgroup${control_group}/memory.peak",
    )
    assert "/sys/fs/cgroup${control_group}/memory.peak" in script
    assert "CGroupMemoryPeak=" in script
    assert "CGroupMemoryPeak=unsupported" in script
    assert "else main_pid=" not in script
    assert "tail -5 || true" not in script


def test_status_reports_what_the_disk_holds():
    script = tasks._status_script()

    assert "df -h / | tail -1" in script
    assert f"sudo du -sh {tasks.REMOTE_DATA} 2>/dev/null || true" in script
    assert "sudo journalctl --disk-usage" in script


def _rebuild_context(monkeypatch, tmp_path, answer: str):
    remote_scripts = []
    _write_deploy_env(monkeypatch, tmp_path, "ECHOWORDS_DEPLOY_HOST=ubuntu@203.0.113.10\n")
    monkeypatch.setattr(tasks, "_ssh", lambda _context, script: remote_scripts.append(script))
    monkeypatch.setattr(tasks, "_health_check", lambda _context: None)
    monkeypatch.setattr("builtins.input", lambda _prompt="": answer)
    return remote_scripts


@pytest.mark.parametrize("answer", ["", "no", "y", "YES", " yes please "])
def test_rebuild_note_type_deletes_nothing_without_a_typed_confirmation(
    monkeypatch,
    tmp_path,
    answer,
):
    remote_scripts = _rebuild_context(monkeypatch, tmp_path, answer)

    tasks.rebuild_note_type.body(_Context([]))

    assert not any("--yes" in script for script in remote_scripts)
    assert remote_scripts[-1] == "sudo systemctl start echo-words"


def test_rebuild_note_type_runs_the_cli_under_the_settings_the_service_uses():
    """The CLI has to resolve what the service resolves: another data dir would find
    no collection and report nothing to rebuild while production stays broken, and
    without the AnkiWeb credentials the deletion could not be uploaded. The file is
    named, never sourced and never spread across a command line: it holds a password,
    a shell would run whatever that password contains, and a command line is public."""
    for confirmed in (False, True):
        script = tasks._rebuild_note_type_script(confirmed=confirmed)
        assert f"--env-file {tasks.REMOTE_DEPLOY_ENV}" in script
        assert f"source {tasks.REMOTE_DEPLOY_ENV}" not in script
        assert "ECHOWORDS_ANKIWEB" not in script
        assert "ECHOWORDS_DATA_DIR" not in script
        assert script.index("systemctl stop echo-words") < script.index("rebuild-note-type")
        assert script.endswith("--yes") is confirmed


@pytest.mark.parametrize("answer", ["", "no", "y", "YES", " yes please "])
def test_the_label_sweep_writes_nothing_without_a_typed_confirmation(
    monkeypatch,
    tmp_path,
    answer,
):
    remote_scripts = _rebuild_context(monkeypatch, tmp_path, answer)

    tasks.clear_sense_labels.body(_Context([]))

    assert not any("--yes" in script for script in remote_scripts)
    assert remote_scripts[-1] == "sudo systemctl start echo-words"


def test_the_label_sweep_names_what_it_would_empty_before_it_empties_it(monkeypatch, tmp_path):
    remote_scripts = _rebuild_context(monkeypatch, tmp_path, "yes")

    tasks.clear_sense_labels.body(_Context([]))

    named, emptied = remote_scripts[0], remote_scripts[1]
    assert "--yes" not in named
    assert emptied.endswith("--yes")
    assert remote_scripts[-1] == "sudo systemctl start echo-words"


def test_the_label_sweep_runs_the_cli_under_the_settings_the_service_uses():
    """Another data dir would find another collection, report nothing to empty, and
    leave the labels the operator asked about untouched. The env file is named rather
    than sourced: it holds a password, and a shell would run what that password says."""
    for confirmed in (False, True):
        script = tasks._clear_sense_labels_script(confirmed=confirmed)
        assert f"--env-file {tasks.REMOTE_DEPLOY_ENV}" in script
        assert f"source {tasks.REMOTE_DEPLOY_ENV}" not in script
        assert "ECHOWORDS_ANKIWEB" not in script
        assert script.index("systemctl stop echo-words") < script.index("clear-sense-labels")
        assert script.endswith("--yes") is confirmed


def test_rebuild_note_type_counts_before_it_deletes(monkeypatch, tmp_path):
    remote_scripts = _rebuild_context(monkeypatch, tmp_path, "yes")

    tasks.rebuild_note_type.body(_Context([]))

    counted, deleted = remote_scripts[0], remote_scripts[1]
    assert "--yes" not in counted
    assert deleted.endswith("--yes")
    assert remote_scripts[-1] == "sudo systemctl start echo-words"


def test_rebuild_note_type_restarts_the_service_when_the_delete_fails(monkeypatch, tmp_path):
    """The confirmation sits between the stop and the start: no path may leave it down."""
    remote_scripts = _rebuild_context(monkeypatch, tmp_path, "yes")

    def fail_the_delete(_context, script):
        remote_scripts.append(script)
        if "--yes" in script:
            raise RuntimeError("remote command exited 1")

    monkeypatch.setattr(tasks, "_ssh", fail_the_delete)

    with pytest.raises(RuntimeError):
        tasks.rebuild_note_type.body(_Context([]))

    assert remote_scripts[-1] == "sudo systemctl start echo-words"


def test_rebuild_note_type_restarts_the_service_when_the_operator_interrupts(monkeypatch, tmp_path):
    remote_scripts = _rebuild_context(monkeypatch, tmp_path, "yes")

    def interrupt(_prompt=""):
        raise KeyboardInterrupt

    monkeypatch.setattr("builtins.input", interrupt)

    with pytest.raises(KeyboardInterrupt):
        tasks.rebuild_note_type.body(_Context([]))

    assert remote_scripts[-1] == "sudo systemctl start echo-words"


class _SuiteContext:
    """Records what `inv test` runs, and fails the build where asked to."""

    def __init__(self, *, build_fails=False):
        self.commands = []
        self.environments = []
        self.build_fails = build_fails

    def run(self, command, env=None, **_kwargs):
        self.commands.append(command)
        self.environments.append(env)
        if self.build_fails and command.endswith("run build"):
            raise UnexpectedExit(_Result("", failed=True))


def _suite_checkout(monkeypatch, tmp_path, *, frontend_installed):
    webapp = tmp_path / "webapp"
    webapp.mkdir()
    (webapp / "package-lock.json").write_text("{}")
    if frontend_installed:
        (webapp / "node_modules").mkdir()
        (webapp / "node_modules" / ".package-lock.json").write_text("{}")
    static = tmp_path / "_static"
    static.mkdir()
    (static / "index.html").write_text("a bundle built from older sources")
    monkeypatch.setattr(tasks, "WEBAPP_PATH", webapp)
    monkeypatch.setattr(tasks, "STATIC_PATH", static)
    return webapp


def test_the_suite_rebuilds_an_existing_bundle_before_any_test_loads_it(monkeypatch, tmp_path):
    webapp = _suite_checkout(monkeypatch, tmp_path, frontend_installed=True)
    context = _SuiteContext()

    tasks.test.body(context)

    assert context.commands == [
        f"npm --prefix {webapp} run build",
        "uv run pytest",
        f"npm --prefix {webapp} run test",
    ]


def test_the_bundle_is_built_with_the_version_the_server_reports(monkeypatch, tmp_path):
    _suite_checkout(monkeypatch, tmp_path, frontend_installed=True)
    context = _SuiteContext()

    tasks._run_build(context)

    assert context.environments == [{"APP_VERSION": __version__}]


def test_a_failed_build_stops_the_suite(monkeypatch, tmp_path):
    webapp = _suite_checkout(monkeypatch, tmp_path, frontend_installed=True)
    context = _SuiteContext(build_fails=True)

    with pytest.raises(UnexpectedExit):
        tasks.test.body(context)

    assert context.commands == [f"npm --prefix {webapp} run build"]


def test_the_suite_without_the_frontend_installed_builds_nothing(monkeypatch, tmp_path):
    _suite_checkout(monkeypatch, tmp_path, frontend_installed=False)
    context = _SuiteContext()

    tasks.test.body(context)

    assert context.commands == ["uv run pytest"]
