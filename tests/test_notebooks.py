"""Check paired notebooks, execution jobs, Binder generation and the book."""

import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from importlib.machinery import PathFinder
from pathlib import Path

import nbformat
import yaml

try:
    import jupytext
except ImportError:  # pragma: no cover - exercised via skipUnless below
    jupytext = None  # type: ignore[assignment]

try:
    from nbclient import NotebookClient
except ImportError:  # pragma: no cover - exercised via skipUnless below
    NotebookClient = None  # type: ignore[assignment,misc]

ENGINES: tuple[str, ...] = (
    "aiida",
    "cwl",
    "executorlib",
    "jobflow",
    "pyiron_base",
    "pyiron_workflow",
    "universal_workflow",
)
FAMILIES: tuple[str, ...] = ("arithmetic", "nfdi", "quantum_espresso")


class TestNotebookGeneration(unittest.TestCase):
    def test_example_sources_do_not_shadow_engine_imports(self):
        """Example directories leave engine imports available to installed packages."""
        root: Path = Path(__file__).resolve().parents[1]
        for directory in (root / "example_workflows").iterdir():
            if not directory.is_dir():
                continue
            for engine in (
                "aiida",
                "cwl",
                "executorlib",
                "jobflow",
                "pyiron_base",
                "pyiron_workflow",
            ):
                with self.subTest(directory=directory.name, engine=engine):
                    self.assertIsNone(PathFinder.find_spec(engine, [str(directory)]))

    def test_notebook_jobs_stop_on_first_execution_failure(self):
        """Every notebook job fails when the first Papermill invocation fails."""
        root: Path = Path(__file__).resolve().parents[1]
        pipeline = yaml.safe_load((root / ".github/workflows/pipeline.yml").read_text())
        with tempfile.TemporaryDirectory() as temporary:
            directory: Path = Path(temporary)
            shutil.copytree(root / ".github", directory / ".github")
            (directory / ".github/scripts/generate-notebooks.sh").write_text("exit 0\n")
            (directory / "example_workflows/quantum_espresso/espresso").mkdir(
                parents=True
            )
            for name in ("nfdi", "arithmetic"):
                (directory / "example_workflows" / name).mkdir()
            log: Path = directory / "executions.log"
            for name, body in {
                "papermill": 'echo "$1" >> "$EXECUTION_LOG"\n[[ "$1" != aiida.ipynb ]]\n',
            }.items():
                executable: Path = directory / name
                executable.write_text(f"#!/usr/bin/env bash\n{body}")
                executable.chmod(0o755)
            environment: dict[str, str] = {
                **os.environ,
                "PATH": f"{directory}{os.pathsep}{os.environ['PATH']}",
                "EXECUTION_LOG": str(log),
            }
            for job in ("arithmetic", "nfdi4ing", "quantumespresso"):
                with self.subTest(job=job):
                    step = next(
                        step
                        for step in pipeline["jobs"][job]["steps"]
                        if step.get("name") == "Tests"
                    )
                    script: Path = directory / f"{job}.sh"
                    script.write_text(step["run"])
                    result = subprocess.run(
                        # Isolate CI's shell flags from local login profiles.
                        [
                            "bash",
                            "--noprofile",
                            "--norc",
                            *shlex.split(step["shell"].format(script))[1:],
                        ],
                        cwd=directory,
                        env=environment,
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(log.read_text().splitlines(), ["aiida.ipynb"])
                    log.unlink()

    def test_binder_generates_all_examples_without_support_notebooks(self):
        """Binder generates 21 unexecuted notebooks and leaves support modules alone."""
        root: Path = Path(__file__).resolve().parents[1]
        commands: list[str] = [
            line
            for line in (root / "binder/postBuild").read_text().splitlines()
            if line.startswith("bash .github/scripts/generate-notebooks.sh ")
        ]
        self.assertEqual(len(commands), 1)
        engines: set[str] = {
            "aiida",
            "cwl",
            "executorlib",
            "jobflow",
            "pyiron_base",
            "pyiron_workflow",
            "universal_workflow",
        }
        expected: set[str] = {
            f"example_workflows/{directory}/{engine}.ipynb"
            for directory in ("arithmetic", "nfdi", "quantum_espresso")
            for engine in engines
        }
        with tempfile.TemporaryDirectory() as temporary:
            destination: Path = Path(temporary)
            shutil.copytree(root / ".github", destination / ".github")
            for source in (root / "example_workflows").glob("*/*.py"):
                target: Path = destination / source.relative_to(root)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)
            environment: dict[str, str] = {
                **os.environ,
                "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}",
            }
            subprocess.run(
                ["bash", "-euc", commands[0]],
                cwd=destination,
                env=environment,
                check=True,
                capture_output=True,
                text=True,
            )
            generated: set[str] = {
                str(path.relative_to(destination))
                for path in destination.rglob("*.ipynb")
            }
            self.assertEqual(generated, expected)
            for name in sorted(expected):
                with self.subTest(notebook=name):
                    notebook = nbformat.read(destination / name, as_version=4)
                    self.assertEqual(notebook.metadata.kernelspec.name, "python3")
                    self.assertTrue(notebook.cells)
                    for cell in notebook.cells:
                        self.assertNotIn("Generated setup", cell.source)
                        if cell.cell_type == "code":
                            self.assertIsNone(cell.execution_count)
                            self.assertEqual(cell.outputs, [])

    @unittest.skipUnless(jupytext is not None, "jupytext is not installed")
    def test_paired_notebooks_are_pristine_and_match_sources(self):
        """Tracked paired notebooks mirror the Python sources with no state."""
        root: Path = Path(__file__).resolve().parents[1]
        self.assertFalse((root / "notebooks").exists())
        self.assertFalse((root / ".github/scripts/generate_notebooks.py").exists())
        sources: list[Path] = sorted(
            (root / "example_workflows").glob("*/*_notebook.py")
        )
        self.assertEqual(len(sources), 21)
        expected: set[str] = {
            f"example_workflows/{family}/{engine}.ipynb"
            for family in FAMILIES
            for engine in ENGINES
        }
        actual: set[str] = {
            str(path.relative_to(root))
            for path in (root / "example_workflows").glob("*/*.ipynb")
            if not path.name.endswith("_out.ipynb")
        }
        self.assertEqual(actual, expected)
        assert jupytext is not None
        for source in sources:
            paired: Path = source.with_name(
                source.name.removesuffix("_notebook.py") + ".ipynb"
            )
            with self.subTest(notebook=paired.relative_to(root)):
                self.assertFalse(paired.name.endswith("_notebook.ipynb"))
                notebook = nbformat.read(paired, as_version=4)
                reference = jupytext.read(str(source))
                self.assertEqual(notebook.metadata.kernelspec.name, "python3")
                self.assertEqual(
                    [(c.cell_type, c.source.rstrip()) for c in notebook.cells],
                    [(c.cell_type, c.source.rstrip()) for c in reference.cells],
                )
                for cell in notebook.cells:
                    self.assertNotIn("Generated setup", cell.source)
                    if cell.cell_type == "code":
                        self.assertIsNone(cell.execution_count)
                        self.assertEqual(cell.outputs, [])

    @unittest.skipUnless(NotebookClient is not None, "nbclient is not installed")
    def test_kernel_in_paired_location_reads_support_files(self):
        """A kernel beside workflow.py reads relative files with no setup cell."""
        root: Path = Path(__file__).resolve().parents[1]
        family: Path = root / "example_workflows/arithmetic"
        with tempfile.TemporaryDirectory() as temporary:
            destination: Path = Path(temporary)
            shutil.copyfile(family / "workflow.py", destination / "workflow.py")
            shutil.copyfile(family / "workflow.json", destination / "workflow.json")
            (destination / "source").mkdir()
            (destination / "source/input.txt").write_text("support data")
            probe: str = (
                "import json\nfrom pathlib import Path\nfrom workflow import get_sum\n"
                "assert get_sum(x=1, y=2) == 3\n"
                "assert json.loads(Path('workflow.json').read_text())['nodes']\n"
                "assert Path('source/input.txt').read_text() == 'support data'\n"
            )
            notebook = nbformat.v4.new_notebook(
                cells=[nbformat.v4.new_code_cell(source=probe)],
                metadata={
                    "kernelspec": {
                        "name": "python3",
                        "language": "python",
                        "display_name": "Python 3",
                    }
                },
            )
            assert NotebookClient is not None
            client = NotebookClient(
                notebook,
                timeout=60,
                kernel_name="python3",
                resources={"metadata": {"path": str(destination)}},
            )
            client.execute()
            cell = notebook.cells[0]
            self.assertEqual(cell.outputs, [])
            self.assertIsNotNone(cell.execution_count)

    def _hook_repository(self, destination: Path) -> Path:
        root: Path = Path(__file__).resolve().parents[1]
        shutil.copytree(root / ".github/scripts", destination / ".github/scripts")
        family: Path = destination / "example_workflows/arithmetic"
        family.mkdir(parents=True)
        for name in ("aiida_notebook.py", "aiida.ipynb"):
            shutil.copyfile(root / "example_workflows/arithmetic" / name, family / name)
        shutil.copyfile(
            root / ".pre-commit-config.yaml", destination / ".pre-commit-config.yaml"
        )
        for command in (
            ["git", "init", "-q"],
            ["git", "add", ".github", "example_workflows", ".pre-commit-config.yaml"],
        ):
            subprocess.run(command, cwd=destination, check=True)
        message: Path = destination / "message.txt"
        message.write_text("Notebook fixture\n")
        subprocess.run(
            [
                "git",
                "-c",
                "user.name=Notebook Test",
                "-c",
                "user.email=test@example.org",
                "commit",
                "-q",
                "-F",
                str(message),
            ],
            cwd=destination,
            check=True,
        )
        message.unlink()
        return family / "aiida.ipynb"

    def _run_hook(self, destination: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["pre-commit", "run", "notebook-pairs"],
            cwd=destination,
            check=False,
            capture_output=True,
            text=True,
            timeout=180,
        )

    def _assert_hook_fails_then_passes(
        self, destination: Path, paired: Path, source: Path
    ) -> None:
        first = self._run_hook(destination=destination)
        self.assertNotEqual(first.returncode, 0, first.stdout + first.stderr)
        self.assertTrue(paired.exists())
        subprocess.run(
            ["git", "add", str(source), str(paired)], cwd=destination, check=True
        )
        second = self._run_hook(destination=destination)
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)

    @unittest.skipUnless(shutil.which("pre-commit"), "pre-commit is not installed")
    def test_hook_regenerates_stale_source(self):
        """A stale Python source fails the hook until the pair is staged."""
        with tempfile.TemporaryDirectory() as temporary:
            destination: Path = Path(temporary)
            paired: Path = self._hook_repository(destination=destination)
            source: Path = paired.with_name("aiida_notebook.py")
            source.write_text(source.read_text() + "\n# stale-notebook-pairs\n")
            subprocess.run(["git", "add", str(source)], cwd=destination, check=True)
            self._assert_hook_fails_then_passes(
                destination=destination, paired=paired, source=source
            )
            self.assertIn("stale-notebook-pairs", paired.read_text())

    @unittest.skipUnless(shutil.which("pre-commit"), "pre-commit is not installed")
    def test_hook_recreates_staged_deletion(self):
        """A staged paired-notebook deletion is recreated and fails first."""
        with tempfile.TemporaryDirectory() as temporary:
            destination: Path = Path(temporary)
            paired: Path = self._hook_repository(destination=destination)
            source: Path = paired.with_name("aiida_notebook.py")
            subprocess.run(
                ["git", "rm", "-q", str(paired)], cwd=destination, check=True
            )
            self._assert_hook_fails_then_passes(
                destination=destination, paired=paired, source=source
            )

    @unittest.skipUnless(shutil.which("pre-commit"), "pre-commit is not installed")
    def test_hook_restores_executed_notebook(self):
        """A locally executed paired notebook is reset to pristine."""
        with tempfile.TemporaryDirectory() as temporary:
            destination: Path = Path(temporary)
            paired: Path = self._hook_repository(destination=destination)
            source: Path = paired.with_name("aiida_notebook.py")
            notebook = nbformat.read(paired, as_version=4)
            code = next(c for c in notebook.cells if c.cell_type == "code")
            code.execution_count = 42
            code.outputs = [
                nbformat.v4.new_output("stream", name="stdout", text="stale")
            ]
            nbformat.write(notebook, paired)
            subprocess.run(["git", "add", str(paired)], cwd=destination, check=True)
            self._assert_hook_fails_then_passes(
                destination=destination, paired=paired, source=source
            )
            restored = nbformat.read(paired, as_version=4)
            for cell in restored.cells:
                if cell.cell_type == "code":
                    self.assertIsNone(cell.execution_count)
                    self.assertEqual(cell.outputs, [])

    @unittest.skipUnless(shutil.which("jupyter-book"), "jupyter-book is not installed")
    def test_book_builds_paired_pages_without_notebooks_tree(self):
        """The book publishes exactly the 21 paired pages and no notebooks/."""
        root: Path = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as temporary:
            destination: Path = Path(temporary)
            shutil.copyfile(root / "README.md", destination / "README.md")
            for source in (root / "documentation").iterdir():
                if source.suffix in (".md", ".png", ".yml"):
                    shutil.copyfile(source, destination / source.name)
            for paired in (root / "example_workflows").glob("*/*.ipynb"):
                target: Path = destination / paired.relative_to(root)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(paired, target)
            subprocess.run(
                [
                    "jupyter-book",
                    "build",
                    str(destination),
                    "--path-output",
                    str(destination / "public"),
                ],
                check=True,
                capture_output=True,
                text=True,
                timeout=180,
            )
            html: Path = destination / "public/_build/html"
            pages: set[Path] = {
                path.relative_to(html)
                for path in html.glob("example_workflows/*/*.html")
            }
            expected: set[Path] = {
                Path("example_workflows") / family / f"{engine}.html"
                for family in FAMILIES
                for engine in ENGINES
            }
            self.assertEqual(pages, expected)
            self.assertFalse((html / "notebooks").exists())
