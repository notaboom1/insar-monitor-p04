"""These checks must not fabricate or bless real reference evidence."""
import importlib.util
import json
from pathlib import Path
import sys
import pytest

TOOLS=Path(__file__).resolve().parents[1]/'tools'
sys.path.insert(0,str(TOOLS))
from real_corpus_gate import run_matrix, ComparisonError


def _write(tmp_path, data):
    path=tmp_path/'matrix.json'
    path.write_text(json.dumps(data))
    return path


def test_matrix_must_declare_exact_coverage(tmp_path):
    source = _write(tmp_path,{'schema_version':'1.0','kind':'ISCE2_S1_REAL_REFERENCE_MATRIX',
        'required_coverage':[{'platform':'S1C','workflow':'raw_focusing'}], 'comparisons':[]})
    with pytest.raises(ComparisonError, match='Nonempty'):
        run_matrix(source)
    source=_write(tmp_path,{'schema_version':'1.0','kind':'ISCE2_S1_REAL_REFERENCE_MATRIX',
        'required_coverage':[{'platform':'S1C','workflow':'raw_focusing'}],
        'comparisons':[{'platform':'S1A','workflow':'raw_focusing','manifest':'x.json','thresholds':'y.json'}]})
    with pytest.raises(ComparisonError, match='undeclared'):
        run_matrix(source)


def test_matrix_rejects_synthetic_without_numerical_comparison(tmp_path):
    (tmp_path/'reference.json').write_text('{"data_kind":"synthetic_test_only"}')
    (tmp_path/'limits.json').write_text('{"max_phase_rmse_rad":0.05}')
    source = _write(tmp_path,{'schema_version':'1.0','kind':'ISCE2_S1_REAL_REFERENCE_MATRIX',
        'required_coverage':[{'platform':'S1C','workflow':'raw_focusing'}],
        'comparisons':[{'platform':'S1C','workflow':'raw_focusing',
                        'manifest':'reference.json','thresholds':'limits.json'}]})
    with pytest.raises(ComparisonError, match='cannot contain synthetic'):
        run_matrix(source)


def test_matrix_refuses_path_escape_and_duplicate_keys(tmp_path):
    outside=tmp_path.parent/'outside.json'
    outside.write_text('{}')
    source=_write(tmp_path,{'schema_version':'1.0','kind':'ISCE2_S1_REAL_REFERENCE_MATRIX',
        'required_coverage':[{'platform':'S1C','workflow':'raw_focusing'}],
        'comparisons':[{'platform':'S1C','workflow':'raw_focusing','manifest':'../outside.json','thresholds':'limits.json'}]})
    with pytest.raises(ComparisonError,match='Unsafe'):
        run_matrix(source)
    source.write_text('{"schema_version":"1.0","schema_version":"1.0"}')
    with pytest.raises(ComparisonError,match='Duplicate JSON key'):
        run_matrix(source)
