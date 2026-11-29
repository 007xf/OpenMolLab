import pytest

from test_backend import BASE, client, ok


@pytest.mark.contract
def test_qpcr_quality(tmp_path):
    with client(tmp_path, False) as c:
        path = BASE + "/quality/qpcr/standard-curve"
        result = ok(c.post(path, json={"levels": [
            {"quantity": 1, "cq": [30, 30]},
            {"quantity": 10, "cq": [26.7, 26.7]},
            {"quantity": 100, "cq": [23.4, 23.4]},
        ]}))
        assert result["slope"] == pytest.approx(-3.3)
        assert result["r_squared"] == pytest.approx(1)
        assert result["efficiency_percent"] == pytest.approx(100 * (10 ** (1/3.3) - 1))
        assert c.post(path, json={"levels": [{"quantity": x, "cq": [20]} for x in (1, 10, 100)]}).status_code == 422


@pytest.mark.contract
def test_sanger_rejects_invalid_sample(tmp_path):
    with client(tmp_path, False) as c:
        path = BASE + "/quality/sanger"
        response = c.post(path, files={"file": ("fake.ab1", b"no peaks")})
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "INVALID_AB1"


@pytest.mark.contract
def test_synthetic_abi_read_summary(tmp_path):
    import struct

    from openmollab.storage import sha256
    header = b"ABIF" + struct.pack(">H4sI2H3I", 101, b"tdir", 1, 1023, 28, 2, 56, 64)
    def tagged(tag, value):
        return struct.pack(">4sI2H2I", tag, 2, 2, 1, len(value), len(value)) + value + b"\0" * (4-len(value)) + b"\0"*4
    sample = header.ljust(64,b"\0") + tagged(b"PBAS", b"ACGT") + tagged(b"PCON", bytes([10,20,30,40]))
    sample = sample.ljust(128,b"\0")
    with client(tmp_path, False) as c:
        report = ok(c.post(BASE+"/quality/sanger",files={"file":("synthetic.ab1",sample)}))
        assert report["base_calls"] == "ACGT"
        assert report["q20_fraction"] == .75
        assert report["phred"] == [10,20,30,40]
        assert report["source_sha256"] == sha256(sample)
