from osgym_evolve.cli import main


def test_bundled_samples(capsys):
    assert main(["samples"]) == 0
    assert '"passed": true' in capsys.readouterr().out

