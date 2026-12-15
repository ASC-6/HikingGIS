import pytest

from app.gpx import GPXError, parse_gpx


def parse_times(*times):
    points = ''.join(f'<trkpt lat="0" lon="{i * .001}"><ele>100</ele>'
                     + (f'<time>{time}</time>' if time is not None else '')
                     + '</trkpt>' for i, time in enumerate(times))
    return parse_gpx(f'<gpx><trk><trkseg>{points}</trkseg></trk></gpx>'.encode())


def test_mixed_offsets_across_midnight_compare_absolute_time():
    result = parse_times('2026-11-12T00:30:00+08:00', '2026-11-11T18:00:00Z', '2026-11-11T23:00:00-02:00')
    assert result['start_time'] == '2026-11-11T16:30:00+00:00'
    assert result['end_time'] == '2026-11-12T01:00:00+00:00'
    assert any('不同 UTC 偏移' in w for w in result['warnings'])


def test_different_offsets_same_instant_and_fractional_seconds():
    result = parse_times('2026-11-12T08:00:00+08:00', '2026-11-12T00:00:00Z', '2026-11-11T19:00:00-05:00')
    assert result['start_time'] == result['end_time'] == '2026-11-12T00:00:00+00:00'
    fractions = parse_times('2026-11-12T00:00:00.1Z', '2026-11-12T00:00:00Z')
    assert fractions['start_time'] == '2026-11-12T00:00:00+00:00'
    assert fractions['end_time'] == '2026-11-12T00:00:00.100000+00:00'


def test_unzoned_time_preserved_but_not_assumed_to_be_utc_or_local():
    original = '2026-11-12T08:00:00'
    result = parse_times(original, '2026-11-12T01:00:00Z')
    point = result['segments'][0][0]
    assert point['time'] is None
    assert point['time_original'] == original
    assert result['start_time'] == result['end_time'] == '2026-11-12T01:00:00+00:00'
    assert any('未声明时区' in w for w in result['warnings'])


def test_missing_and_all_unzoned_times_have_quality_warnings():
    result = parse_times(None, '', '2026-11-12T08:00:00')
    assert result['start_time'] is result['end_time'] is None
    assert any('2 个有效轨迹点缺少记录时间' in w for w in result['warnings'])
    assert any('记录日期不可用' in w for w in result['warnings'])
    partial = parse_times(None, '2026-11-12T00:00:00Z')
    assert partial['start_time'] == partial['end_time'] == '2026-11-12T00:00:00+00:00'


def test_invalid_time_is_still_rejected():
    with pytest.raises(GPXError, match='时间格式无效'):
        parse_times('not-a-time')
