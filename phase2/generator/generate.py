#!/usr/bin/env python3
"""
generate.py - synthetic data for the tables that cannot be collected from public pages
(users, discount codes, orders, order items, payments, enrollments, lesson progress,
reviews, review likes).

It READS the real data already loaded in PostgreSQL (courses, prices, lessons, real
rating distribution, students counters) and WRITES CSV files into data/synthetic/.
load_synthetic.sql then loads them. Nothing real is deleted or modified.

Patterns taken from the real data
    * course popularity ~ the public "students" counter of each course
    * rating distribution of synthetic reviews ~ distribution of real reviews
    * orders only contain paid courses; free courses are enrolled for free (order_id NULL)
Consistency rules guaranteed by construction (they match the schema constraints)
    * enrollment: one row per (user, course); a purchased one points to an order item of the
      SAME user and the SAME course; the order is 'paid' and has exactly one successful payment
    * payment amount = sum(price_at_purchase) with the discount code applied (same ROUND rule as SQL)
    * lesson progress only for lessons of the enrolled course, dated after the enrollment
    * reviews only for enrolled users, at most one per (user, course)
    * discount codes are never used after they expire or beyond max_uses

Usage (project root, after build_real.sql):
    python generator/generate.py --users 2000 --orders 3000 --seed 42
    python generator/generate.py --help
Connection: standard libpq variables (PGHOST, PGPORT, PGUSER, PGPASSWORD, PGDATABASE) or --dsn.
"""
import argparse
import csv
import getpass
import random
from bisect import bisect_left
from datetime import datetime, timedelta, timezone
from itertools import accumulate
from pathlib import Path

import psycopg2

FIRST = ["علی", "محمد", "رضا", "امیر", "حسین", "مهدی", "سارا", "مریم", "زهرا", "نرگس", "فاطمه", "نیما",
         "کیان", "پارسا", "الهام", "نگار", "آرش", "سینا", "ملیکا", "هلیا"]
LAST = ["احمدی", "حسینی", "رضایی", "کریمی", "موسوی", "جعفری", "صادقی", "رحیمی", "مرادی", "کاظمی",
        "عباسی", "نوری", "قاسمی", "یوسفی", "اکبری", "سلطانی", "حیدری", "طاهری", "فتحی", "زارعی"]
COMMENTS = ["دوره‌ی بسیار مفیدی بود", "توضیحات واضح و کاربردی", "برای شروع عالی است", "کمی سطحش بالاتر از انتظارم بود",
            "مثال‌های عملی خوبی داشت", "ارزش خرید داشت", "سرعت تدریس مناسب بود", "پیشنهاد می‌کنم", None, None, None]
METHODS = ["gateway", "gateway", "gateway", "snapp_pay"]


def half_up(n, d):
    """integer ROUND(n / d) for n >= 0 (PostgreSQL rounds .5 up, Python round() does not)."""
    return (2 * n + d) // (2 * d)


def final_price(price, discount):
    return half_up(price * (100 - discount), 100)


def weighted_sampler(rng, weights):
    cum = list(accumulate(weights))
    total = cum[-1]
    return lambda: min(bisect_left(cum, rng.random() * total), len(weights) - 1)


def fmt(dt):
    return dt.strftime("%Y-%m-%d %H:%M:%S+00")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dsn", default="", help="libpq connection string (default: PG* environment variables)")
    ap.add_argument("--prompt-password", action="store_true", help="prompt for the database password without echoing it")
    ap.add_argument("--out", default="data/synthetic")
    ap.add_argument("--users", type=int, default=2000, help="number of synthetic users")
    ap.add_argument("--orders", type=int, default=3000, help="number of synthetic orders")
    ap.add_argument("--max-items", type=int, default=3, help="max courses per order")
    ap.add_argument("--free-per-user", type=float, default=1.0, help="average free enrollments per user")
    ap.add_argument("--review-rate", type=float, default=0.30, help="share of enrollments that get a review")
    ap.add_argument("--like-rate", type=float, default=1.5, help="average likes per synthetic review")
    ap.add_argument("--start", default="2025-01-01", help="first possible date (YYYY-MM-DD)")
    ap.add_argument("--end", default="2026-12-01", help="last possible date (YYYY-MM-DD)")
    ap.add_argument("--seed", type=int, default=42, help="random seed (same seed = same data)")
    a = ap.parse_args()
    rng = random.Random(a.seed)
    start = datetime.fromisoformat(a.start).replace(tzinfo=timezone.utc)
    end = datetime.fromisoformat(a.end).replace(tzinfo=timezone.utc)
    span = int((end - start).total_seconds())

    def rand_dt(lo, hi):
        lo, hi = max(lo, start), min(hi, end)
        if hi <= lo:
            return lo
        return lo + timedelta(seconds=rng.randrange(int((hi - lo).total_seconds()) + 1))

    # ------------------------------------------------------------------ read real data
    password = getpass.getpass("PostgreSQL password: ") if a.prompt_password else None
    con = psycopg2.connect(a.dsn, **({"password": password} if password is not None else {}))
    cur = con.cursor()
    cur.execute("SELECT course_id, price, discount_percent, COALESCE(source_students, 0) FROM course ORDER BY course_id")
    courses = cur.fetchall()
    if not courses:
        raise SystemExit("no courses in the database - run build_real.sql first")
    cur.execute("SELECT course_id, chapter_no, lesson_no FROM lesson ORDER BY course_id, chapter_no, lesson_no")
    lessons = {}
    for cid, ch, ls in cur.fetchall():
        lessons.setdefault(cid, []).append((ch, ls))
    cur.execute("SELECT rating, COUNT(*) FROM review WHERE data_origin = 'real' GROUP BY rating ORDER BY rating")
    dist = dict(cur.fetchall())
    cur.execute("SELECT COALESCE(MAX(user_id),0), COALESCE(MAX(order_id),0), COALESCE(MAX(code_id),0), "
                "COALESCE(MAX(review_id),0) FROM (SELECT user_id, NULL::int AS order_id, NULL::int AS code_id, NULL::int AS review_id FROM users "
                "UNION ALL SELECT NULL, order_id, NULL, NULL FROM orders UNION ALL SELECT NULL, NULL, code_id, NULL FROM discount_code "
                "UNION ALL SELECT NULL, NULL, NULL, review_id FROM review) t")
    max_user, max_order, max_code, max_review = cur.fetchone()
    cur.execute("SELECT review_id FROM review WHERE data_origin = 'real' ORDER BY review_id")
    real_reviews = [r[0] for r in cur.fetchall()]
    con.close()

    rating_values = [1, 2, 3, 4, 5]
    rating_weights = [dist.get(r, 0) for r in rating_values]
    if sum(rating_weights) == 0:
        rating_weights = [2, 3, 8, 25, 62]          # fallback when there are no real reviews
        print("note: no real reviews found, using a default rating distribution")
    paid = [(c, p, d, s) for c, p, d, s in courses if final_price(p, d) > 0]
    free = [(c, p, d, s) for c, p, d, s in courses if final_price(p, d) == 0]
    pick_paid = weighted_sampler(rng, [max(1, s) ** 0.7 for _, _, _, s in paid]) if paid else None
    pick_free = weighted_sampler(rng, [max(1, s) ** 0.7 for _, _, _, s in free]) if free else None
    price_of = {c: (p, d) for c, p, d, _ in courses}
    print(f"real data: {len(courses)} courses ({len(paid)} paid, {len(free)} free), rating weights {rating_weights}")

    # ------------------------------------------------------------------ users
    users = []                                    # (user_id, created_at)
    for i in range(1, a.users + 1):
        uid = max_user + i
        users.append((uid, rand_dt(start, end - timedelta(days=30))))

    # ------------------------------------------------------------------ discount codes
    codes = []                                    # dict per code
    for i in range(1, max(5, a.orders // 150) + 1):
        expires = None if rng.random() < 0.5 else rand_dt(start + timedelta(days=60), end + timedelta(days=90))
        codes.append(dict(id=max_code + i, code=f"SYN{max_code + i:05d}", pct=rng.choice([10, 15, 20, 30, 50]),
                          expires=expires, max_uses=None if rng.random() < 0.4 else rng.randint(20, 400), used=0))

    # ------------------------------------------------------------------ orders / payments / enrollments
    orders, items, payments, enrollments = [], [], [], []
    enrolled = {}                                 # (user, course) -> enrolled_at
    order_id = max_order
    if paid:
        for _ in range(a.orders):
            order_id += 1
            uid, ucreated = users[rng.randrange(len(users))]
            created = rand_dt(ucreated, end)
            chosen = []
            want = rng.randint(1, a.max_items)
            for _try in range(a.max_items * 3):
                if len(chosen) >= want:
                    break
                c = paid[pick_paid()]
                if c[0] not in {x[0] for x in chosen} and (uid, c[0]) not in enrolled:
                    chosen.append(c)
            if not chosen:                        # user already owns everything he picked: skip order
                order_id -= 1
                continue
            r = rng.random()
            status = "paid" if r < 0.82 else "failed" if r < 0.90 else "cancelled" if r < 0.96 else "pending"
            code = None
            if rng.random() < 0.15:
                cand = rng.choice(codes)
                if (cand["expires"] is None or cand["expires"] > created) and \
                        (cand["max_uses"] is None or cand["used"] < cand["max_uses"]):
                    code = cand
                    if status == "paid":
                        cand["used"] += 1
            orders.append((order_id, uid, code["id"] if code else None, created, status))
            total = 0
            for c, p, d, _ in chosen:
                pap = final_price(p, d)
                total += pap
                items.append((order_id, c, pap))
            amount = half_up(total * (100 - code["pct"]), 100) if code else total
            if status == "paid":
                t = created
                if rng.random() < 0.15:           # one failed attempt, then a successful one
                    t += timedelta(minutes=rng.randint(1, 10))
                    payments.append((order_id, rng.choice(METHODS), amount, "failed", None))
                paid_at = t + timedelta(minutes=rng.randint(1, 15))
                payments.append((order_id, rng.choice(METHODS), amount, "success", paid_at))
                for c, *_ in chosen:
                    enrolled[(uid, c)] = paid_at
                    enrollments.append((uid, c, paid_at, order_id))
            elif status in ("failed", "cancelled"):
                payments.append((order_id, rng.choice(METHODS), amount, "failed", None))
            else:
                payments.append((order_id, rng.choice(METHODS), amount, "pending", None))

    # free enrollments (order_id NULL)
    if free:
        for uid, ucreated in users:
            k = min(len(free), int(rng.expovariate(1 / a.free_per_user)) if a.free_per_user > 0 else 0)
            for _ in range(k):
                c = free[pick_free()][0]
                if (uid, c) in enrolled:
                    continue
                t = rand_dt(ucreated, end)
                enrolled[(uid, c)] = t
                enrollments.append((uid, c, t, None))

    # ------------------------------------------------------------------ lesson progress
    progress = []
    for uid, c, t, _ in enrollments:
        ls = lessons.get(c)
        if not ls:
            continue
        frac = rng.choice([0, 0, 0.1, 0.25, 0.5, 0.75, 1.0, 1.0])
        done = int(len(ls) * frac)
        cur_t = t
        for ch, l in ls[:done]:
            nxt = cur_t + timedelta(minutes=rng.randint(10, 60 * 24 * 3))
            cur_t = nxt if nxt <= end else max(cur_t, end)
            progress.append((uid, c, ch, l, cur_t))

    # ------------------------------------------------------------------ reviews + likes
    done_by = {}
    for uid, c, ch, l, t in progress:
        done_by[(uid, c)] = done_by.get((uid, c), 0) + 1
    pick_rating = weighted_sampler(rng, rating_weights)
    reviews, review_ids = [], []
    rid = max_review
    for uid, c, t, _ in enrollments:
        n_lessons = len(lessons.get(c, []))
        started = n_lessons == 0 or done_by.get((uid, c), 0) >= max(1, n_lessons // 2)
        if started and rng.random() < a.review_rate:
            rid += 1
            reviews.append((rid, uid, c, rating_values[pick_rating()], rng.choice(COMMENTS),
                            rand_dt(t + timedelta(days=1), end)))
            review_ids.append((rid, uid))
    likes = set()
    target_pool = [r for r, _ in review_ids] + real_reviews[: len(review_ids) // 2 + 1]
    author = dict(review_ids)
    if target_pool and users:
        for _ in range(int(len(review_ids) * a.like_rate)):
            r = rng.choice(target_pool)
            u = users[rng.randrange(len(users))][0]
            if author.get(r) != u:
                likes.add((u, r))

    # ------------------------------------------------------------------ write CSV files
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    def write(name, header, rows):
        with open(out / name, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(header)
            for r in rows:
                w.writerow(["" if v is None else (fmt(v) if isinstance(v, datetime) else v) for v in r])
        print(f"  {name}: {len(rows)} rows")

    write("users.csv", ["user_id", "full_name", "email", "password_hash", "phone", "created_at"],
          [(u, f"{rng.choice(FIRST)} {rng.choice(LAST)}", f"user{u}@mail.example", "!",
            f"09{rng.randrange(10**9):09d}" if rng.random() < 0.8 else None, t) for u, t in users])
    write("discount_code.csv", ["code_id", "code", "percent", "expires_at", "max_uses"],
          [(c["id"], c["code"], c["pct"], c["expires"], c["max_uses"]) for c in codes])
    write("orders.csv", ["order_id", "user_id", "code_id", "created_at", "status"], orders)
    write("order_item.csv", ["order_id", "course_id", "price_at_purchase"], items)
    write("payment.csv", ["order_id", "method", "amount", "status", "paid_at"], payments)
    write("enrollment.csv", ["user_id", "course_id", "enrolled_at", "order_id"], enrollments)
    write("lesson_progress.csv", ["user_id", "course_id", "chapter_no", "lesson_no", "completed_at"], progress)
    write("review.csv", ["review_id", "user_id", "course_id", "rating", "comment", "created_at"], reviews)
    write("review_like.csv", ["user_id", "review_id"], sorted(likes))
    print("done. next: psql -v ON_ERROR_STOP=1 -d project_db -f load_synthetic.sql")


if __name__ == "__main__":
    main()
