"""Every helper's prompt says to read the intake report first with read_file. In a ROM project read_file reads only
the reference folders the user named, and INTAKE.md sits beside the project, outside them: the agent was refused
(and Claude Code's own Read is denied outside its work folder), so it started without the import's findings."""

import json

import pytest

from decompnet.app import tools
from decompnet.app.engine import RomNetwork
from decompnet.network import NetworkError


def test_read_file_serves_the_intake_report_and_nothing_else_beside_it(tmp_path):
    root = tmp_path / "game"
    root.mkdir()
    (root / "INTAKE.md").write_text("# Intake\ncompiler: gcc 2.7.2\n", encoding="utf-8")
    (root / "secret.txt").write_text("not for agents\n", encoding="utf-8")
    net = RomNetwork(tmp_path / "app.db", tmp_path)
    with net.store.tx() as db:
        db.execute("INSERT INTO projects(slug,name,description,arch,big_endian,root,config) VALUES(?,?,?,?,?,?,?)",
                   ("game", "Game", "", "mips", 0, str(root),
                    json.dumps({"kind": "rom", "intake": {"file": "INTAKE.md", "generated_at": 0}})))

    path = net.intake_file("game")
    assert str(path) in net.intake_line("game")
    for asked in (str(path), "INTAKE.md", "intake.md"):  # as the prompt gives it, and as agents shorten it
        assert "compiler: gcc 2.7.2" in tools._read_file(net, "game", asked)
    for other in (str(root / "secret.txt"), "secret.txt", "../game/INTAKE.md"):
        with pytest.raises(NetworkError):
            tools._read_file(net, "game", other)
