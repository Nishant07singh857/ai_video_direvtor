"""Wave 14 integration tests for Phases 27, 30 (Multi-Org/ACL), 43, 47, and 48."""

import ast
import asyncio
import json
import time
from pathlib import Path

import pytest
import yaml


@pytest.mark.asyncio
async def test_phase27_real_model_trainer_weights_promotion_rollback_and_predict(
    client, auth_headers, tmp_path, monkeypatch
):
    from app.api import model_training as mt_api
    from app.core.config import settings

    monkeypatch.setattr(settings, "MEDIA_STORAGE_ROOT", str(tmp_path / "media"))
    ds_dir = tmp_path / "datasets"
    ds_dir.mkdir(parents=True, exist_ok=True)
    ds_file = ds_dir / "shot_quality.jsonl"
    samples = [
        {"clip_count": 10, "avg_shot_duration": 1.8, "motion_score": 0.78, "audio_energy": 0.7, "pacing_variance": 0.2, "error_penalty": 0.05, "target_score": 0.89},
        {"clip_count": 14, "avg_shot_duration": 1.5, "motion_score": 0.85, "audio_energy": 0.75, "pacing_variance": 0.15, "error_penalty": 0.03, "target_score": 0.93},
        {"clip_count": 8, "avg_shot_duration": 2.4, "motion_score": 0.65, "audio_energy": 0.6, "pacing_variance": 0.22, "error_penalty": 0.1, "target_score": 0.82},
        {"clip_count": 5, "avg_shot_duration": 4.5, "motion_score": 0.35, "audio_energy": 0.4, "pacing_variance": 0.45, "error_penalty": 0.3, "target_score": 0.60},
        {"clip_count": 3, "avg_shot_duration": 7.5, "motion_score": 0.2, "audio_energy": 0.25, "pacing_variance": 0.65, "error_penalty": 0.6, "target_score": 0.42},
        {"clip_count": 2, "avg_shot_duration": 9.5, "motion_score": 0.15, "audio_energy": 0.2, "pacing_variance": 0.75, "error_penalty": 0.8, "target_score": 0.28},
        {"clip_count": 12, "avg_shot_duration": 1.7, "motion_score": 0.8, "audio_energy": 0.72, "pacing_variance": 0.18, "error_penalty": 0.06, "target_score": 0.87},
        {"clip_count": 6, "avg_shot_duration": 3.5, "motion_score": 0.48, "audio_energy": 0.45, "pacing_variance": 0.35, "error_penalty": 0.2, "target_score": 0.69},
    ]
    ds_file.write_text("\n".join(json.dumps(s) for s in samples) + "\n{bad json\n", encoding="utf-8")
    monkeypatch.setattr(mt_api.trainer, "dataset_path", ds_dir)

    r1 = await client.post(
        "/api/v1/model-training/run_pipeline",
        json={"model_type": "RANKING", "version": "v1.0.0", "dataset_filename": "shot_quality.jsonl"},
        headers=auth_headers,
    )
    assert r1.status_code == 200, r1.text
    m1 = r1.json()["model"]
    assert m1["status"] == "SHADOW"
    assert m1["metrics"]["malformed_records"] == 1
    assert m1["metrics"]["train_split"] >= 5
    assert m1["metrics"]["benchmark_passed"] is True
    assert Path(m1["metrics"]["artifact_path"]).is_file()

    p1 = await client.post(f"/api/v1/model-training/models/{m1['model_id']}/promote", headers=auth_headers)
    assert p1.status_code == 200
    assert p1.json()["model"]["status"] == "PRODUCTION"

    r2 = await client.post(
        "/api/v1/model-training/run_pipeline",
        json={"model_type": "RANKING", "version": "v2.0.0", "dataset_filename": "shot_quality.jsonl", "l2_reg": 0.1},
        headers=auth_headers,
    )
    assert r2.status_code == 200
    m2 = r2.json()["model"]
    p2 = await client.post(f"/api/v1/model-training/models/{m2['model_id']}/promote", headers=auth_headers)
    assert p2.status_code == 200
    assert p2.json()["model"]["status"] == "PRODUCTION"
    assert p2.json()["model"]["rollback_version"] == "v1.0.0"

    # Rollback v2 -> v1
    rb = await client.post(f"/api/v1/model-training/models/{m2['model_id']}/rollback", headers=auth_headers)
    assert rb.status_code == 200, rb.text
    assert rb.json()["model"]["version"] == "v1.0.0"
    assert rb.json()["model"]["status"] == "PRODUCTION"

    # Inference on active checkpoint
    pred = await client.post(
        "/api/v1/model-training/predict",
        json={"model_type": "RANKING", "features": {"clip_count": 12, "avg_shot_duration": 1.6, "motion_score": 0.82, "audio_energy": 0.74, "error_penalty": 0.05}},
        headers=auth_headers,
    )
    assert pred.status_code == 200, pred.text
    assert pred.json()["version"] == "v1.0.0"
    assert 0.5 <= pred.json()["predicted_score"] <= 1.0


@pytest.mark.asyncio
async def test_phase30_orgs_teams_and_project_acl_roles(
    client, db_session, auth_headers, test_project, test_timeline
):
    from app.core.security import create_access_token, get_password_hash
    from app.models.user import User

    bob = User(email="bob@example.com", hashed_password=get_password_hash("pw"), full_name="Bob")
    carol = User(email="carol@example.com", hashed_password=get_password_hash("pw"), full_name="Carol")
    outsider = User(email="dave@example.com", hashed_password=get_password_hash("pw"), full_name="Dave")
    db_session.add_all([bob, carol, outsider])
    await db_session.commit()
    for u in (bob, carol, outsider):
        await db_session.refresh(u)

    bob_hdrs = {"Authorization": f"Bearer {create_access_token(subject=str(bob.id))}"}
    carol_hdrs = {"Authorization": f"Bearer {create_access_token(subject=str(carol.id))}"}
    dave_hdrs = {"Authorization": f"Bearer {create_access_token(subject=str(outsider.id))}"}

    # Organizations & Teams
    org_res = await client.post(
        "/api/v1/collaboration/organizations",
        json={"name": "Studio Alpha"},
        headers=auth_headers,
    )
    assert org_res.status_code == 201, org_res.text
    org_id = org_res.json()["id"]

    team_res = await client.post(
        f"/api/v1/collaboration/organizations/{org_id}/teams",
        json={"name": "Post Production"},
        headers=auth_headers,
    )
    assert team_res.status_code == 201
    add_org = await client.post(
        f"/api/v1/collaboration/organizations/{org_id}/members",
        json={"email": "bob@example.com", "role": "editor"},
        headers=auth_headers,
    )
    assert add_org.status_code == 201

    # Project Collaborator invites: Bob=reviewer, Carol=viewer
    inv_bob = await client.post(
        f"/api/v1/collaboration/projects/{test_project.id}/members",
        json={"email": "bob@example.com", "role": "reviewer"},
        headers=auth_headers,
    )
    assert inv_bob.status_code == 201
    inv_carol = await client.post(
        f"/api/v1/collaboration/projects/{test_project.id}/members",
        json={"email": "carol@example.com", "role": "viewer"},
        headers=auth_headers,
    )
    assert inv_carol.status_code == 201

    # Outsider Dave is strictly hidden (404)
    assert (await client.get(f"/api/v1/collaboration/projects/{test_project.id}/permissions", headers=dave_hdrs)).status_code == 404

    # Carol (viewer) can read comments/permissions but cannot comment (403) or lock (403)
    assert (await client.get(f"/api/v1/collaboration/projects/{test_project.id}/comments", headers=carol_hdrs)).status_code == 200
    assert (await client.post(f"/api/v1/collaboration/projects/{test_project.id}/comments", json={"text": "Hi"}, headers=carol_hdrs)).status_code == 403
    assert (await client.post(f"/api/v1/collaboration/timelines/{test_timeline.id}/lock", headers=carol_hdrs)).status_code == 403

    # Bob (reviewer) can post comment (201) but cannot lock timeline (403) until upgraded to editor
    assert (await client.post(f"/api/v1/collaboration/projects/{test_project.id}/comments", json={"text": "Trim @ 2s", "timestamp_seconds": 2.0}, headers=bob_hdrs)).status_code == 201
    assert (await client.post(f"/api/v1/collaboration/timelines/{test_timeline.id}/lock", headers=bob_hdrs)).status_code == 403

    up = await client.patch(
        f"/api/v1/collaboration/projects/{test_project.id}/members/{bob.id}",
        json={"role": "editor"},
        headers=auth_headers,
    )
    assert up.status_code == 200
    assert up.json()["role"] == "editor"
    assert (await client.post(f"/api/v1/collaboration/timelines/{test_timeline.id}/lock", headers=bob_hdrs)).status_code == 200
    assert (await client.post(f"/api/v1/collaboration/timelines/{test_timeline.id}/cursor", json={"position_seconds": 1.5}, headers=bob_hdrs)).status_code == 200

    # Remove Carol -> access revoked (404)
    assert (await client.delete(f"/api/v1/collaboration/projects/{test_project.id}/members/{carol.id}", headers=auth_headers)).status_code == 204
    assert (await client.get(f"/api/v1/collaboration/projects/{test_project.id}/permissions", headers=carol_hdrs)).status_code == 404


@pytest.mark.asyncio
async def test_phase43_scalability_and_concurrent_load_benchmark(
    client, auth_headers, db_session, test_user
):
    # Admin endpoints are superuser-gated; elevate the test user.
    test_user.is_superuser = True
    db_session.add(test_user)
    await db_session.commit()
    bench = await client.get("/api/v1/admin/system/benchmark", headers=auth_headers)
    assert bench.status_code == 200, bench.text
    b_data = bench.json()
    assert b_data["slos_passed"] is True
    assert len(b_data["tiers"]) == 3
    assert b_data["tiers"][-1]["clip_count"] == 250
    assert b_data["embedding_throughput_fps"] > 0

    # Concurrent mixed request load test against live ASGI app
    t0 = time.perf_counter()
    tasks = [
        client.get("/api/v1/health/ready"),
        client.get("/api/v1/rendering/capabilities", headers=auth_headers),
        client.get("/api/v1/admin/system/metrics", headers=auth_headers),
    ] * 6
    responses = await asyncio.gather(*tasks)
    elapsed = time.perf_counter() - t0
    assert all(r.status_code == 200 for r in responses)
    assert elapsed < 5.0

    # Verify locustfile parses cleanly as valid Python with HttpUser
    locust_path = Path(__file__).resolve().parents[2] / "tests" / "performance" / "locustfile.py"
    tree = ast.parse(locust_path.read_text(encoding="utf-8"))
    class_names = {node.name for node in ast.walk(tree) if isinstance(node, ast.ClassDef)}
    assert "DirectorAPIUser" in class_names


@pytest.mark.asyncio
async def test_phase47_separated_celery_queues_and_compose_topology(
    client, auth_headers, db_session, test_user
):
    from app.workers import WORKER_QUEUE_TOPOLOGY, celery_app

    assert {"render_gpu", "ai_analysis", "maintenance"}.issubset(set(WORKER_QUEUE_TOPOLOGY.keys()))
    routes = celery_app.conf.task_routes
    assert routes["app.workers.render_tasks.render_preview_job"]["queue"] == "render_gpu"
    assert routes["app.workers.ai_tasks.analyze_media_ai_job"]["queue"] == "ai_analysis"
    assert routes["app.workers.render_tasks.cleanup_old_renders"]["queue"] == "maintenance"

    # Admin endpoints are superuser-gated; elevate the test user.
    test_user.is_superuser = True
    db_session.add(test_user)
    await db_session.commit()
    q_resp = await client.get("/api/v1/admin/system/queues", headers=auth_headers)
    assert q_resp.status_code == 200
    assert "render_gpu" in q_resp.json()["queues"]
    assert "ai_analysis" in q_resp.json()["queues"]

    root = Path(__file__).resolve().parents[2]
    prod_compose = yaml.safe_load((root / "docker-compose.prod.yml").read_text(encoding="utf-8"))
    services = prod_compose["services"]
    assert "worker-render" in services
    assert "worker-ai" in services
    assert "render_gpu" in services["worker-render"]["command"]
    assert "ai_analysis" in services["worker-ai"]["command"]


@pytest.mark.asyncio
async def test_phase48_deployment_readiness_probes_and_dockerfiles(
    client, auth_headers, db_session, test_user
):
    live = await client.get("/api/v1/health/live")
    assert live.status_code == 200
    assert live.json()["status"] == "alive"

    ready = await client.get("/api/v1/health/ready")
    assert ready.status_code == 200
    r_data = ready.json()
    assert r_data["status"] == "ready"
    assert r_data["checks"]["database"] is True
    assert r_data["checks"]["storage"] is True

    # Admin endpoints are superuser-gated; elevate the test user.
    test_user.is_superuser = True
    db_session.add(test_user)
    await db_session.commit()
    dep = await client.get("/api/v1/admin/system/deployment-check", headers=auth_headers)
    assert dep.status_code == 200
    assert "checks" in dep.json()

    root = Path(__file__).resolve().parents[2]
    df_backend = (root / "docker" / "Dockerfile.backend").read_text(encoding="utf-8")
    assert "ffmpeg" in df_backend
    assert "HEALTHCHECK" in df_backend
