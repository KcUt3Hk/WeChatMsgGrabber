"""Disk-backed history, bounded validation and durable export regressions."""
import hashlib
import json
import tracemalloc
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

import pytest

from models.config import OutputConfig
from services.journal_messages import JournalMessages
from services.message_codec import message_record, iter_json_array
from services.scan_session import ScanSession
from services.storage_manager import StorageManager
from tests.test_p0_regressions import message

pytestmark = pytest.mark.unit


def session_with_rows(tmp_path, count=10):
    s = ScanSession.create(tmp_path, {})
    rows = [message('合成消息 '+str(i), mid='synthetic-'+str(i)) for i in range(count)]
    s.commit(rows, None, {'fingerprint':'synthetic'}, {})
    return s, rows


def test_recovery_is_lazy_and_validates_old_checkpoints(tmp_path, monkeypatch):
    s, rows = session_with_rows(tmp_path)
    state = json.loads(s.path.read_text());state.pop('message_count');s.path.write_text(json.dumps(state))
    def forbidden(*a, **kw):
        raise AssertionError('Whole-journal read is not allowed')
    monkeypatch.setattr(Path, 'read_bytes', forbidden)
    recovered = ScanSession(s.path)
    assert isinstance(recovered.messages, JournalMessages)
    assert list(recovered.messages) == rows
    assert recovered.messages[-1] == rows[-1]
    assert recovered.messages[2:7:2] == rows[2:7:2]
    assert recovered.messages[::-1] == rows[::-1]
    with pytest.raises(IndexError): recovered.messages[10]
    assert all(m.stable_key() in recovered.identities for m in rows)


def test_iterator_does_not_read_later_commits_or_interrupted_tail(tmp_path):
    s, rows = session_with_rows(tmp_path, 1)
    before = iter(s.messages)
    s.commit([message('later',mid='later')],None,s.state['view'],{})
    with s.journal.open('ab') as f:f.write(b'{interrupted')
    assert list(before) == rows
    assert len(ScanSession(s.path).messages)==2


@pytest.mark.parametrize('damage', ['partial', 'invalid', 'count', 'short'])
def test_corrupt_committed_history_fails_closed(tmp_path, damage):
    s,_ = session_with_rows(tmp_path,1)
    state=json.loads(s.path.read_text())
    if damage=='partial':
        s.journal.write_bytes(b'{}');state['committed_bytes']=2
    elif damage=='invalid':
        s.journal.write_bytes(b'{broken}\n');state['committed_bytes']=9
    elif damage=='count':state['message_count']=10
    else:s.journal.write_bytes(b'')
    s.path.write_text(json.dumps(state))
    with pytest.raises(ValueError): ScanSession(s.path)


def test_failed_checkpoint_does_not_advance_view_or_identity_cache(tmp_path):
    s,rows=session_with_rows(tmp_path,1)
    new=message('retry',mid='retry')
    with patch('services.scan_session.write_json',side_effect=OSError('synthetic failure')):
        with pytest.raises(OSError):s.commit([new],None,s.state['view'],{})
    assert list(s.messages)==rows and new.stable_key() not in s.identities
    s.commit([new],None,s.state['view'],{})
    assert list(ScanSession(s.path).messages)==rows+[new]


def test_failed_derived_index_does_not_lose_committed_messages(tmp_path):
    s,rows=session_with_rows(tmp_path,1);new=message('committed',mid='committed')
    with patch.object(s.identities,'update',side_effect=OSError('synthetic index failure')):
        with pytest.raises(OSError):s.commit([new],None,s.state['view'],{})
    restored=ScanSession(s.path)
    assert list(restored.messages)==rows+[new]
    assert new.stable_key() in restored.identities


def test_uncommitted_identity_does_not_consume_batch_on_retry(tmp_path):
    s,rows=session_with_rows(tmp_path,1);new=message('new',mid='new')
    assert list(s.new_messages(rows+[new,new]))==[new]
    assert list(s.new_messages([new]))==[new]
    s.commit([new],None,s.state['view'],{})
    assert list(s.new_messages([new]))==[]


def test_stream_signature_is_identical_to_existing_transaction_signature(tmp_path):
    storage=StorageManager(OutputConfig(directory=str(tmp_path),exclude_fields=['raw_ocr_text']))
    rows=[message('第一行\n第二行\t"Unicode🙂',mid='a'),message('',mid='b')]
    for selected in [[],rows]:
        data=['export',['json','csv'],asdict(storage.config),[m.stable_key() for m in selected],
              [storage._message_to_dict(m) for m in selected]]
        old=hashlib.sha256(json.dumps(data,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        assert storage._export_signature(selected,'export',['json','csv'])==old


def test_one_shot_export_freezes_each_format_and_cleans_spool(tmp_path):
    rows=[message('synthetic '+str(i),mid=str(i)) for i in range(30)]
    storage=StorageManager(OutputConfig(directory=str(tmp_path),enable_deduplication=False,exclude_fields=[]))
    expected=[message_record(m) for m in rows]
    original=storage._write_messages
    def write(*args,**kwargs):
        result=original(*args,**kwargs)
        rows[0].content='changed after freeze'
        return result
    with patch.object(storage,'_write_messages',side_effect=write):
        paths=storage.save_messages_multiple((m for m in rows),'test',['txt','json','csv','md'])
    json_path=next(p for p in paths if p.suffix=='.json')
    assert list(iter_json_array(json_path))==expected
    assert 'changed after freeze' not in next(p for p in paths if p.suffix=='.md').read_text()
    assert not list(tmp_path.glob('.export-input-*'))


@pytest.mark.parametrize('chunk', [1,7,65536])
def test_incremental_array_unicode_nested_and_long_records(tmp_path,chunk):
    path=tmp_path/'rows.json';rows=[{'text':'🙂汉字'*300,'meta':{'n':[1,None,True]}},{}]
    path.write_text(' \n'+json.dumps(rows,ensure_ascii=False)+' \n')
    assert list(iter_json_array(path,chunk_size=chunk))==rows


@pytest.mark.parametrize('text', ['', '{}', '[{},]', '[{}', '[null]', '[{}]x', '[{} {}]', '[{"x":'])
def test_incremental_array_rejects_incomplete_or_invalid_output(tmp_path,text):
    path=tmp_path/'rows.json';path.write_text(text)
    with pytest.raises(ValueError):list(iter_json_array(path,chunk_size=2))


def test_large_history_recovery_does_not_retain_message_payloads(tmp_path):
    s=ScanSession.create(tmp_path,{})
    for batch in range(20):
        s.commit((message(('synthetic '+str(i)+'字'*1000),mid=str(i)) for i in range(batch*100,(batch+1)*100)),None,{}, {})
    tracemalloc.start()
    try:
        tracemalloc.reset_peak();restored=ScanSession(s.path)
        current,peak=tracemalloc.get_traced_memory()
        assert len(restored.messages)==2000
        assert current<600_000 and peak<1_000_000
    finally:tracemalloc.stop()


@pytest.mark.parametrize('median_extra,peak_extra,passed', [(50,120,True),(140,150,False),(20,220,False)])
def test_long_run_memory_gate_checks_medians_and_peaks(median_extra,peak_extra,passed):
    from scripts.p2_scan_benchmark import memory_acceptance
    base=800*1048576
    samples=[{'elapsed_seconds':i,'rss_bytes':base+(median_extra*1048576 if i>=32400 else 0)} for i in range(0,36001,60)]
    result=memory_acceptance(samples,36000,1800,96,base+peak_extra*1048576,base)
    assert result['passed'] is passed
    assert result['reference_samples']>=20 and result['final_samples']>=20


def test_short_or_sparse_run_cannot_pass_memory_gate():
    from scripts.p2_scan_benchmark import memory_acceptance
    samples=[{'elapsed_seconds':2000,'rss_bytes':100}]
    assert memory_acceptance(samples,36000,1800,96,100,100)['passed'] is False
    assert memory_acceptance(samples,300,1800,None,100,100)['required'] is False


def test_stream_comparison_rejects_missing_or_extra_rows():
    from scripts.p2_scan_benchmark import ReplayPipeline
    with pytest.raises(AssertionError):ReplayPipeline._assert_equal(iter([1]),iter([1,2]),'missing')
    with pytest.raises(AssertionError):ReplayPipeline._assert_equal(iter([1,2]),iter([1]),'extra')


def test_new_process_rebuilds_identity_cache_from_committed_history(tmp_path):
    import subprocess, sys, os
    s,rows=session_with_rows(tmp_path,5)
    code='''import sys,json
from services.scan_session import ScanSession
from services.message_codec import message_from_record
s=ScanSession(sys.argv[1])
assert len(s.messages)==len(s.identities)==5
m=message_from_record({'id':'child-message','sender':'Synthetic','content':'child committed','message_type':'text','captured_at':'2026-01-01T10:00:00'})
with s.lock():s.commit([m],None,s.state['view'],{})
print(json.dumps({'rows':len(s.messages),'keys':len(s.identities)}))
'''
    child=subprocess.run([sys.executable,'-c',code,str(s.path)],capture_output=True,text=True,
                         env={**os.environ,'PYTHONDONTWRITEBYTECODE':'1'},timeout=20)
    assert child.returncode==0,child.stderr
    assert json.loads(child.stdout)=={'rows':6,'keys':6}
    restored=ScanSession(s.path)
    assert len(restored.messages)==6 and restored.messages[-1].content=='child committed'
    assert list(s.messages)==rows


def test_lazy_view_rejects_one_shot_source_without_consuming_it(tmp_path):
    storage=StorageManager(OutputConfig(directory=str(tmp_path)))
    row=message('one shot');source=iter([row])
    with pytest.raises(TypeError):storage.output_view(source)
    assert list(source)==[row]


def test_middle_run_gap_prevents_sleep_time_being_counted_as_stability():
    from scripts.p2_scan_benchmark import memory_acceptance
    samples=[{'elapsed_seconds':i,'rss_bytes':100} for i in range(0,36001,60) if not 12000<i<13200]
    result=memory_acceptance(samples,36000,1800,96,100,100)
    assert result['passed'] is False and result['max_progress_gap_seconds']>180
