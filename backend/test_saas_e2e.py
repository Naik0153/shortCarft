import asyncio
import time
import uuid

import httpx

from db_service import deduct_credit, InsufficientCreditsError


async def run_saas_e2e():
    base = "http://127.0.0.1:8000"
    async with httpx.AsyncClient(base_url=base, timeout=120.0) as client:
        # 1. Health, Plans, & Dedicated Auth Pages
        h = (await client.get("/api/health")).json()
        assert h["status"] == "ok"
        login_pg = await client.get("/login")
        signup_pg = await client.get("/signup")
        assert login_pg.status_code == 200 and "no-store" in login_pg.headers.get("cache-control", "")
        assert signup_pg.status_code == 200 and "50 Free Credits" in signup_pg.text
        p = (await client.get("/api/plans")).json()
        assert len(p["plans"]) == 3
        print("1. Health, Plans, /login & /signup pages passed.")

        # 2. Disposable email rejection (exact & subdomain)
        for bad_email in ["spam@mailinator.com", "sub@foo.yopmail.com", "tmp@10minutemail.com"]:
            r = await client.post("/api/auth/signup", json={"email": bad_email, "password": "password123"})
            assert r.status_code == 400, f"Expected 400 for {bad_email}, got {r.status_code}"
            assert "Disposable" in r.json()["detail"]
        print("2. Disposable email blocking passed.")

        # 3. Unauthenticated request blocked (401)
        unauth = await client.post("/api/analyze", json={"url": "youtu.be/jNQXAC9IVRw"})
        assert unauth.status_code == 401
        print("3. Auth gate (401 unauthenticated) passed.")

        # 4. Signup with permanent email -> 50 free credits + ledger entry
        test_email = f"creator_{uuid.uuid4().hex[:8]}@gmail.com"
        su = await client.post(
            "/api/auth/signup",
            json={"email": test_email, "password": "strongpassword", "full_name": "Test Creator"},
        )
        assert su.status_code == 200, su.text
        su_data = su.json()
        token = su_data["access_token"]
        user_id = su_data["user"]["id"]
        assert su_data["user"]["credits_balance"] == 50
        assert su_data["user"]["plan_id"] == "free"
        headers = {"Authorization": f"Bearer {token}"}
        print(f"4. Signup granted 50 free credits to {test_email}.")

        # 5. Analyze YouTube video -> deducts 1 credit (49 remaining)
        an = await client.post("/api/analyze", headers=headers, json={"url": "youtu.be/jNQXAC9IVRw", "max_clips": 1})
        assert an.status_code == 200, an.text
        an_data = an.json()
        assert an_data["user"]["credits_balance"] == 49
        clip = an_data["clips"][0]
        print(f"5. Analyze deducted 1 credit -> balance={an_data['user']['credits_balance']}")

        # 6. 4K UHD (2160x3840) Render + Thumbnail generation -> deducts 1 credit (48 remaining)
        t0 = time.time()
        ren = await client.post(
            "/api/render",
            headers=headers,
            json={
                "video_id": an_data["video_id"],
                "youtube_url": an_data["youtube_url"],
                "clip_id": clip["id"],
                "title": "4K Verification Clip",
                "start": clip["start"],
                "end": min(clip["end"], clip["start"] + 3.0),
                "resolution": "4k",
                "virality_score": clip["virality_score"],
                "transcript": clip["transcript"],
            },
        )
        assert ren.status_code == 200, ren.text
        ren_data = ren.json()
        assert ren_data["user"]["credits_balance"] == 48
        job_id = ren_data["job_id"]

        st = None
        for _ in range(180):
            await asyncio.sleep(1.0)
            jr = await client.get(f"/api/jobs/{job_id}", headers=headers)
            st = jr.json()
            if st["status"] in ("completed", "failed"):
                break
        assert st and st["status"] == "completed", f"4K render failed: {st}"
        assert st["resolution"] == "4k"
        assert st["output_url"] and st["thumbnail_url"]
        vid_res = await client.get(st["output_url"])
        thm_res = await client.get(st["thumbnail_url"])
        assert vid_res.status_code == 200 and len(vid_res.content) > 50_000
        assert thm_res.status_code == 200 and len(thm_res.content) > 1_000
        print(f"6. 4K UHD (2160x3840) MP4 + Thumbnail passed in {time.time() - t0:.1f}s ({len(vid_res.content)} bytes)")

        # 7. Verify transactions ledger & saved clips library
        txs = (await client.get("/api/billing/transactions", headers=headers)).json()["transactions"]
        assert len(txs) >= 3
        saved = (await client.get("/api/library/clips", headers=headers)).json()["clips"]
        assert len(saved) >= 1 and saved[0]["resolution"] == "4k"
        print(f"7. Transactions ({len(txs)}) & Saved 4K Clips ({len(saved)}) verified.")

        # 8. Free hard-stop at 0 credits (402) + Pro Upgrade (1,000 credits) + Watermark Policy
        from models import RenderRequest
        from main import _enforce_watermark_policy

        free_req = RenderRequest(video_id="abc", youtube_url="https://youtu.be/abc", clip_id="c1", start=0, end=10, remove_watermark=True)
        _enforce_watermark_policy(free_req, {"plan_id": "free"})
        assert free_req.caption_style.permanent_watermark_text == "Made with ShortCraft"

        await deduct_credit(user_id, 48, "test_exhaust", "Exhaust remaining free credits for test")
        blocked = await client.post("/api/analyze", headers=headers, json={"url": "youtu.be/jNQXAC9IVRw"})
        assert blocked.status_code == 402
        assert "Upgrade to Pro" in blocked.json()["detail"]

        upg = await client.post("/api/billing/sandbox-activate", headers=headers, json={"target_id": "pro"})
        assert upg.status_code == 200
        upg_user = upg.json()["user"]
        assert upg_user["plan_id"] == "pro"
        assert upg_user["credits_balance"] == 1000

        pro_req = RenderRequest(video_id="abc", youtube_url="https://youtu.be/abc", clip_id="c1", start=0, end=10, remove_watermark=True)
        _enforce_watermark_policy(pro_req, upg_user)
        assert pro_req.caption_style.permanent_watermark_text is None
        print("8. Free hard-stop (402), Pro upgrade (1,000 credits), & Watermark policy verified.")


if __name__ == "__main__":
    asyncio.run(run_saas_e2e())
