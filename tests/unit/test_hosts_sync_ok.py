"""D-07 : ``host_sync.ok`` est exigé — un fichier préservé ou absent n'est pas une synchronisation réussie."""

from __future__ import annotations

import contextlib
import io
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest
from typer.testing import CliRunner

from grimoire.cli.app import app
from grimoire.cli.cmd_up import _step_host_sync, _UpState
from grimoire.core import regular_file
from grimoire.hosts.emitters import base
from grimoire.hosts.probe import probe_hosts
from grimoire.hosts.sync import selected_host_ids, sync_host_surfaces
from grimoire.tools import project_upgrade


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "project-context.yaml").write_text(
        'project:\n  name: "Demo Sync"\nagents:\n  archetype: "minimal"\nhosts:\n  enabled: ["claude"]\n',
        encoding="utf-8",
    )
    return tmp_path


_CANONICAL = "[`.github/copilot-instructions.md`](.github/copilot-instructions.md)"
#: Tels que la 3.32.0 les écrivait.
_OLD_POINTERS = {
    "CLAUDE.md": (
        "# Demo Sync — Claude Code\n\n"
        "Ce projet utilise **Grimoire Kit**. Les instructions agent canoniques sont dans "
        "`.github/copilot-instructions.md` (importées ci-dessous).\n\n@.github/copilot-instructions.md\n"
    ),
    "AGENTS.md": (
        "# Demo Sync — Agent instructions\n\n"
        f"Ce projet utilise **Grimoire Kit**. Source de vérité des instructions agent : {_CANONICAL}.\n\n"
        "Tout assistant (Codex, Claude, Gemini, Copilot, Cursor) suit ce fichier : agents, workflows, mémoire et "
        "standard agentique gouverné y sont décrits.\n"
    ),
    "GEMINI.md": (
        "# Demo Sync — Gemini CLI\n\n"
        f"Ce projet utilise **Grimoire Kit**. Instructions agent canoniques : {_CANONICAL}.\n"
    ),
}


def _hand_edit(project: Path) -> None:
    readme = project / ".claude" / "README.md"
    readme.write_text(readme.read_text(encoding="utf-8") + "\nnote perso\n", encoding="utf-8")


class TestHostSyncOk:
    def test_des_sources_en_crlf_ne_passent_pas_pour_modifiees(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Sous Windows, un checkout git met les sources en CRLF : la seconde synchronisation doit rester propre."""
        real = regular_file.open_regular

        @contextlib.contextmanager
        def crlf(path: Path) -> Iterator[io.BytesIO]:
            with real(path) as handle:
                yield io.BytesIO(handle.read().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))

        monkeypatch.setattr(regular_file, "open_regular", crlf)
        assert sync_host_surfaces(project).ok
        outcome = sync_host_surfaces(project)
        assert outcome.conflicts == ()
        assert outcome.written == ()

    def test_un_fichier_deja_signe_en_crlf_est_repris(self, project: Path) -> None:
        """Une version précédente a signé le fichier avec ses fins de ligne CRLF : il est au kit, pas à l'utilisateur."""
        assert sync_host_surfaces(project).ok
        readme = project / ".claude" / "README.md"
        propre = readme.read_bytes()
        readme.write_bytes(base.stamp(propre.decode().replace("\n", "\r\n")).encode())
        assert readme.read_bytes() != propre
        outcome = sync_host_surfaces(project)
        assert outcome.ok and outcome.conflicts == ()
        assert readme.read_bytes() == propre

    def test_un_fichier_preserve_n_est_pas_une_synchronisation_reussie(self, project: Path) -> None:
        assert sync_host_surfaces(project).ok
        _hand_edit(project)
        outcome = sync_host_surfaces(project)
        assert not outcome.ok
        assert outcome.conflicts == (".claude/README.md",)
        assert ".claude/README.md" in outcome.warning
        assert outcome.to_dict()["ok"] is False

    def test_up_ne_declare_pas_a_jour_un_hote_dont_un_fichier_est_preserve(self, project: Path) -> None:
        sync_host_surfaces(project)
        _hand_edit(project)
        state = _UpState()
        _step_host_sync(state, project, dry_run=False, blocked=False)
        assert state.steps[-1].status == "failed"
        assert ".claude/README.md" in state.steps[-1].detail
        assert state.failed

    def test_up_ignore_les_conflits_d_un_hote_desactive(self, project: Path) -> None:
        sync_host_surfaces(project)
        (project / "GEMINI.md").write_text("# a moi\n", encoding="utf-8")  # gemini n'est pas dans hosts.enabled
        state = _UpState()
        _step_host_sync(state, project, dry_run=False, blocked=False)
        assert state.steps[-1].status == "done"

    @pytest.mark.parametrize(("host", "name"), [("claude", "CLAUDE.md"), ("gemini", "GEMINI.md"), ("codex", "AGENTS.md")])
    def test_un_fichier_d_instructions_deja_la_ne_bloque_rien(
        self, project: Path, monkeypatch: pytest.MonkeyPatch, host: str, name: str
    ) -> None:
        """La personne avait déjà son ``CLAUDE.md`` : il reste tel quel, et ``up``, la sonde et la mise à jour passent."""
        self._enable(project, host)
        (project / name).write_text("# À moi\n\nUtilise des tabulations.\n", encoding="utf-8")

        outcome = sync_host_surfaces(project)
        state = _UpState()
        _step_host_sync(state, project, dry_run=False, blocked=False)

        assert outcome.ok and outcome.preserved == (name,)
        assert state.steps[-1].status == "done"
        assert name in state.steps[-1].detail
        assert probe_hosts(project, tuple(selected_host_ids(project))).ok
        assert self._apply(project, monkeypatch).ok
        assert (project / name).read_text(encoding="utf-8") == "# À moi\n\nUtilise des tabulations.\n"

    @pytest.mark.parametrize("ending", ["", "crlf", "bom"])
    @pytest.mark.parametrize(("host", "name"), [("claude", "CLAUDE.md"), ("gemini", "GEMINI.md"), ("codex", "AGENTS.md")])
    def test_un_ancien_pointeur_du_kit_intact_est_mis_a_jour(self, project: Path, host: str, name: str, ending: str) -> None:
        """Écrit en entier, sans marqueur, par les versions 3.9 à 3.33 : il n'est pas à la personne."""
        self._enable(project, host)
        text = _OLD_POINTERS[name]
        raw = {"": text, "crlf": text.replace("\n", "\r\n"), "bom": f"\ufeff{text}"}[ending]
        (project / name).write_bytes(raw.encode())

        outcome = sync_host_surfaces(project)

        assert outcome.ok and name in outcome.written
        assert "grimoire:begin" in (project / name).read_text(encoding="utf-8")
        assert "Ce projet utilise **Grimoire Kit**" not in (project / name).read_text(encoding="utf-8")

    @pytest.mark.parametrize(("host", "name"), [("claude", "CLAUDE.md"), ("gemini", "GEMINI.md"), ("codex", "AGENTS.md")])
    def test_un_ancien_pointeur_du_kit_complete_a_la_main_se_tranche(self, project: Path, host: str, name: str) -> None:
        self._enable(project, host)
        (project / name).write_text(_OLD_POINTERS[name] + "\nUtilise des tabulations.\n", encoding="utf-8")

        outcome = sync_host_surfaces(project)

        assert outcome.conflicts == (name,) and outcome.preserved == ()

    @staticmethod
    def _enable(project: Path, host: str) -> None:
        config = project / "project-context.yaml"
        config.write_text(config.read_text(encoding="utf-8").replace('"claude"', f'"{host}"'), encoding="utf-8")

    def test_un_fichier_vide_partage_par_un_lien_reste_vide(self, project: Path, tmp_path_factory: pytest.TempPathFactory) -> None:
        """``CLAUDE.md`` -> un fichier hors du projet : y écrire toucherait d'autres projets."""
        shared = tmp_path_factory.mktemp("ailleurs") / "commun.md"
        shared.write_text("", encoding="utf-8")
        try:
            (project / "CLAUDE.md").symlink_to(shared)
        except OSError:
            pytest.skip("liens symboliques non permis ici")

        outcome = sync_host_surfaces(project)

        assert outcome.ok and outcome.preserved == ("CLAUDE.md",)
        assert shared.read_text(encoding="utf-8") == ""

    def test_doctor_ne_reproche_pas_un_claude_md_personnel(self, project: Path) -> None:
        (project / "CLAUDE.md").write_text("# À moi\n", encoding="utf-8")
        sync_host_surfaces(project)

        result = CliRunner().invoke(app, ["-o", "json", "doctor", str(project)])

        assert "host_sync_claude" not in result.output

    def test_un_bloc_du_kit_modifie_reste_un_conflit(self, project: Path) -> None:
        sync_host_surfaces(project)
        target = project / "CLAUDE.md"
        target.write_text(target.read_text(encoding="utf-8").replace("Contrat de complétion", "Contrat"), encoding="utf-8")

        assert sync_host_surfaces(project).conflicts == ("CLAUDE.md",)

    def test_un_fichier_vide_recoit_le_bloc(self, project: Path) -> None:
        (project / "CLAUDE.md").write_text("\n", encoding="utf-8")

        assert "CLAUDE.md" in sync_host_surfaces(project).written

    def _apply(self, project: Path, monkeypatch: pytest.MonkeyPatch) -> project_upgrade.ApplyResult:
        ok = subprocess.CompletedProcess([], 0, stdout="", stderr="")
        monkeypatch.setattr(project_upgrade, "_run_grimoire", lambda *a, **k: ok)
        monkeypatch.setattr(project_upgrade, "_doctor_checks", lambda _t: [])
        monkeypatch.setattr(project_upgrade, "probe_hook", lambda *a, **k: project_upgrade.ProbeResult(True, "ok"))
        return project_upgrade.apply_upgrade(project)

    def test_apply_refuse_quand_les_surfaces_hotes_manquent_apres_up(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        result = self._apply(project, monkeypatch)  # `up` simulé « réussi » sans avoir rien écrit
        assert not result.ok
        assert "host_sync" in result.failing_checks
        assert ".claude/settings.json" in result.host_drift

    def test_apply_passe_quand_les_surfaces_sont_a_jour(self, project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        sync_host_surfaces(project)
        result = self._apply(project, monkeypatch)
        assert result.ok and result.host_drift == ()
        assert result.to_dict()["host_drift"] == []
