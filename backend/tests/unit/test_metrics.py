from app.services import metrics


def lines(m):
    return m.render()


def test_requests_are_counted_by_route_template_and_status_class():
    m = metrics.HttpMetrics()
    m.observe("GET", "/projects/{project_id}", 200, 0.02)
    m.observe("GET", "/projects/{project_id}", 404, 0.01)
    m.observe("GET", "/projects/{project_id}", 200, 0.03)
    out = lines(m)
    assert 'atlas_http_requests_total{method="GET",route="/projects/{project_id}",status_class="2xx"} 2' in out
    assert 'atlas_http_requests_total{method="GET",route="/projects/{project_id}",status_class="4xx"} 1' in out


def test_histogram_buckets_are_cumulative_and_end_with_inf():
    m = metrics.HttpMetrics()
    for seconds in (0.004, 0.02, 3.0, 50.0):
        m.observe("GET", "/x", 200, seconds)
    out = {line.rsplit(" ", 1)[0]: line.rsplit(" ", 1)[1] for line in lines(m) if line.startswith("atlas_http_request_duration")}
    assert out['atlas_http_request_duration_seconds_bucket{route="/x",le="0.005"}'] == "1"
    assert out['atlas_http_request_duration_seconds_bucket{route="/x",le="0.025"}'] == "2"
    assert out['atlas_http_request_duration_seconds_bucket{route="/x",le="5.0"}'] == "3"
    assert out['atlas_http_request_duration_seconds_bucket{route="/x",le="+Inf"}'] == "4"
    assert out['atlas_http_request_duration_seconds_count{route="/x"}'] == "4"
    assert float(out['atlas_http_request_duration_seconds_sum{route="/x"}']) == 53.024


def test_label_values_are_escaped():
    assert metrics.labels(name='a"b\\c\nd') == '{name="a\\"b\\\\c\\nd"}'
    assert metrics.labels() == ""


def test_an_empty_registry_still_has_valid_headers():
    out = lines(metrics.HttpMetrics())
    assert out[0].startswith("# HELP atlas_http_requests_total") and "# TYPE atlas_http_request_duration_seconds histogram" in out
