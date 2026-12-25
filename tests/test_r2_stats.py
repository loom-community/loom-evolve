import pytest

from loom_evolve.experiment_stats import paired_bootstrap


def test_paired_bootstrap_is_deterministic():
    a=[1,1,0,1];b=[1,0,0,0]
    assert paired_bootstrap(a,b)==paired_bootstrap(a,b)
    assert paired_bootstrap(a,b)['difference']==.5

def test_bootstrap_rejects_unpaired_samples():
    with pytest.raises(ValueError): paired_bootstrap([1],[0,1])
