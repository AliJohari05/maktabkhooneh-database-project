-- =====================================================================
-- queries.sql | Phase 2
--   PART A: five (+2) data-understanding queries on the REAL data
--   PART B: final service queries (phase-1 features, adapted to the v2 schema)
-- Run:  psql -d project_db -f queries.sql
-- Write down the result and a one-line conclusion of every query A1..A7 in the report.
-- =====================================================================

-- =====================================================================
-- PART A - understanding the real data
-- =====================================================================

-- A1. Missing values: which course attributes are often empty?
--     (shows which columns should stay nullable and which can be NOT NULL)
SELECT COUNT(*)                                                       AS courses,
       COUNT(*) FILTER (WHERE description IS NULL)                    AS no_description,
       COUNT(*) FILTER (WHERE slug IS NULL)                           AS no_slug,
       COUNT(*) FILTER (WHERE organization_id IS NULL)                AS no_publisher,
       COUNT(*) FILTER (WHERE source_rating_avg IS NULL)              AS no_rating,
       COUNT(*) FILTER (WHERE source_students IS NULL)                AS no_students_counter,
       COUNT(*) FILTER (WHERE prerequisites_text IS NULL)             AS no_prerequisites,
       COUNT(*) FILTER (WHERE price = 0)                              AS free_courses,
       COUNT(*) FILTER (WHERE category_id IN (SELECT category_id FROM category WHERE slug = 'uncategorized')) AS uncategorized,
       ROUND(100.0 * COUNT(*) FILTER (WHERE description IS NULL) / NULLIF(COUNT(*), 0), 1) AS pct_no_description
FROM course;

-- A2. Are the source identifiers unique? (course id / slug / category slug / review id)
--     and can category NAMES repeat under different parents? (why category.name is not UNIQUE)
SELECT 'course.course_id' AS key, COUNT(*) AS total, COUNT(DISTINCT course_id) AS distinct_values FROM course
UNION ALL SELECT 'course.slug',        COUNT(slug),        COUNT(DISTINCT slug)        FROM course
UNION ALL SELECT 'category.slug',      COUNT(slug),        COUNT(DISTINCT slug)        FROM category
UNION ALL SELECT 'category.name',      COUNT(name),        COUNT(DISTINCT name)        FROM category
UNION ALL SELECT 'review.source_id',   COUNT(source_id),   COUNT(DISTINCT source_id)   FROM review WHERE data_origin = 'real'
UNION ALL SELECT 'instructor.slug',    COUNT(slug),        COUNT(DISTINCT slug)        FROM instructor;

-- A3. Distribution over categories (top-level category = the root of each course's category path)
--     and over levels.
WITH RECURSIVE path AS (
    SELECT category_id, name, category_id AS root_id, name AS root_name FROM category c
    WHERE NOT EXISTS (SELECT 1 FROM category_parent cp WHERE cp.category_id = c.category_id)
    UNION
    SELECT c.category_id, c.name, p.root_id, p.root_name FROM path p
    JOIN category_parent cp ON cp.parent_id = p.category_id JOIN category c ON c.category_id = cp.category_id
)
SELECT p.root_name AS top_category, COUNT(*) AS courses,
       ROUND(100.0 * COUNT(*) / SUM(COUNT(*)) OVER (), 1) AS pct,
       COUNT(*) FILTER (WHERE co.price = 0) AS free
FROM course co JOIN path p ON p.category_id = co.category_id
GROUP BY p.root_name ORDER BY courses DESC LIMIT 15;

SELECT level, COUNT(*) AS courses, ROUND(AVG(price)) AS avg_price FROM course GROUP BY level ORDER BY courses DESC;

-- A4. Ranges of numeric attributes (price in Toman, discount, rating, lesson length in minutes)
SELECT 'price' AS attribute, MIN(price)::numeric AS min, MAX(price)::numeric AS max, ROUND(AVG(price)) AS avg,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY price)::numeric AS median,
       percentile_cont(0.9) WITHIN GROUP (ORDER BY price)::numeric AS p90 FROM course
UNION ALL SELECT 'discount_percent', MIN(discount_percent), MAX(discount_percent), ROUND(AVG(discount_percent)),
       percentile_cont(0.5) WITHIN GROUP (ORDER BY discount_percent), percentile_cont(0.9) WITHIN GROUP (ORDER BY discount_percent) FROM course
UNION ALL SELECT 'source_rating_avg', MIN(source_rating_avg), MAX(source_rating_avg), ROUND(AVG(source_rating_avg), 2),
       percentile_cont(0.5) WITHIN GROUP (ORDER BY source_rating_avg), percentile_cont(0.9) WITHIN GROUP (ORDER BY source_rating_avg) FROM course
UNION ALL SELECT 'source_students', MIN(source_students), MAX(source_students), ROUND(AVG(source_students)),
       percentile_cont(0.5) WITHIN GROUP (ORDER BY source_students), percentile_cont(0.9) WITHIN GROUP (ORDER BY source_students) FROM course
UNION ALL SELECT 'lesson.duration_min', MIN(duration_min), MAX(duration_min), ROUND(AVG(duration_min)),
       percentile_cont(0.5) WITHIN GROUP (ORDER BY duration_min), percentile_cont(0.9) WITHIN GROUP (ORDER BY duration_min) FROM lesson;

-- A5. Relationship cardinalities: instructors per course, lessons per course, courses per instructor
--     (confirms the many-to-many design and shows typical sizes)
WITH ic AS (SELECT course_id, COUNT(*) AS n FROM course_instructor GROUP BY course_id)
SELECT 'instructors per course' AS measure, COALESCE(ic.n, 0) AS value, COUNT(*) AS courses
FROM course co LEFT JOIN ic USING (course_id) GROUP BY COALESCE(ic.n, 0)
UNION ALL
SELECT 'courses per instructor', n, COUNT(*) FROM (SELECT instructor_id, COUNT(*) AS n FROM course_instructor GROUP BY instructor_id) x GROUP BY n
ORDER BY measure, value;

SELECT COUNT(*) AS courses, ROUND(AVG(lessons), 1) AS avg_lessons, MIN(lessons) AS min_lessons, MAX(lessons) AS max_lessons,
       COUNT(*) FILTER (WHERE lessons = 0) AS courses_without_lessons
FROM (SELECT co.course_id, COUNT(l.lesson_no) AS lessons FROM course co LEFT JOIN lesson l USING (course_id) GROUP BY co.course_id) t;

-- A6. (extra) Ratings and collected text reviews are different populations; this ratio is not completeness.
SELECT COUNT(*) AS courses_with_counter, SUM(source_rating_cnt) AS site_counter_total,
       SUM(r.n) AS collected_reviews, ROUND(100.0 * SUM(r.n) / NULLIF(SUM(source_rating_cnt), 0), 1) AS collected_pct
FROM course co LEFT JOIN (SELECT course_id, COUNT(*) AS n FROM review WHERE data_origin = 'real' GROUP BY course_id) r USING (course_id)
WHERE source_rating_cnt IS NOT NULL;

-- A7. (extra) Do lesson types vary? (how many 'other' types did the mapping not recognise?)
SELECT type, COUNT(*) AS lessons, ROUND(100.0 * COUNT(*) / SUM(COUNT(*)) OVER (), 1) AS pct FROM lesson GROUP BY type ORDER BY lessons DESC;

-- =====================================================================
-- PART B - final service queries (the five phase-1 features)
-- =====================================================================

-- B1 (catalog). Category tree with number of courses directly in each node
WITH RECURSIVE tree AS (
    SELECT category_id, name, 0 AS depth, LPAD(category_id::text, 6, '0') AS sort_path, ARRAY[category_id] AS visited FROM category c
    WHERE NOT EXISTS (SELECT 1 FROM category_parent cp WHERE cp.category_id = c.category_id)
    UNION ALL
    SELECT c.category_id, c.name, t.depth + 1, t.sort_path || '/' || LPAD(c.category_id::text, 6, '0'), t.visited || c.category_id
    FROM tree t JOIN category_parent cp ON cp.parent_id = t.category_id JOIN category c ON c.category_id = cp.category_id
    WHERE NOT c.category_id = ANY(t.visited)
)
SELECT REPEAT('    ', depth) || name AS category,
       (SELECT COUNT(*) FROM course co WHERE co.category_id = tree.category_id) AS direct_courses
FROM tree ORDER BY sort_path LIMIT 30;

-- B2 (catalog). Best rated courses with a certificate: final price, publisher and instructors
SELECT co.course_id, co.title, o.name AS publisher, co.level, co.price,
       ROUND(co.price * (100 - co.discount_percent) / 100.0)::int AS final_price,
       co.source_rating_avg AS rating, co.source_students AS students,
       STRING_AGG(u.full_name, ', ' ORDER BY u.full_name) AS instructors
FROM course co
LEFT JOIN organization o ON o.organization_id = co.organization_id
LEFT JOIN course_instructor ci ON ci.course_id = co.course_id
LEFT JOIN users u ON u.user_id = ci.instructor_id
WHERE co.has_certificate AND co.source_rating_avg IS NOT NULL
GROUP BY co.course_id, o.name
ORDER BY co.source_rating_avg DESC, co.source_students DESC NULLS LAST LIMIT 10;

-- B3 (course structure). Chapters, lessons, total length and quizzes per course
SELECT co.title, COUNT(DISTINCT ch.chapter_no) AS chapters, COUNT(l.lesson_no) AS lessons,
       COALESCE(SUM(l.duration_min), 0) AS total_minutes,
       COUNT(*) FILTER (WHERE l.type = 'quiz') AS quizzes
FROM course co
JOIN chapter ch ON ch.course_id = co.course_id
LEFT JOIN lesson l ON l.course_id = ch.course_id AND l.chapter_no = ch.chapter_no
GROUP BY co.course_id, co.title
HAVING COUNT(l.lesson_no) >= 2
ORDER BY total_minutes DESC LIMIT 10;

-- B4 (purchase, synthetic orders). Revenue per course from PAID orders
SELECT co.title, COUNT(*) AS sales, SUM(oi.price_at_purchase) AS revenue, ROUND(AVG(oi.price_at_purchase)) AS avg_price
FROM order_item oi
JOIN orders o  ON o.order_id = oi.order_id AND o.status = 'paid'
JOIN course co ON co.course_id = oi.course_id
GROUP BY co.course_id, co.title
ORDER BY revenue DESC LIMIT 10;

-- B5 (purchase). Orders whose successful payment differs from items - discount (must return 0 rows)
SELECT o.order_id
FROM orders o
JOIN (SELECT order_id, SUM(price_at_purchase) AS t FROM order_item GROUP BY order_id) i USING (order_id)
LEFT JOIN discount_code d ON d.code_id = o.code_id
LEFT JOIN payment p ON p.order_id = o.order_id AND p.status = 'success'
WHERE o.status = 'paid' AND COALESCE(p.amount, -1) <> ROUND(i.t * (100 - COALESCE(d.percent, 0)) / 100.0);

-- B6 (learning progress). Progress per course: average completion of enrolled users
WITH total AS (SELECT course_id, COUNT(*) AS n FROM lesson GROUP BY course_id),
     done  AS (SELECT user_id, course_id, COUNT(*) AS m FROM lesson_progress GROUP BY user_id, course_id)
SELECT co.title, COUNT(*) AS enrolled,
       ROUND(AVG(100.0 * COALESCE(d.m, 0) / t.n), 1) AS avg_progress_pct,
       COUNT(*) FILTER (WHERE COALESCE(d.m, 0) = t.n) AS finished
FROM enrollment e
JOIN course co ON co.course_id = e.course_id
JOIN total t ON t.course_id = e.course_id
LEFT JOIN done d ON d.user_id = e.user_id AND d.course_id = e.course_id
GROUP BY co.course_id, co.title ORDER BY enrolled DESC LIMIT 10;

-- B7 (reviews). Rating histogram of the REAL reviews of the most reviewed course, with a running share
WITH top AS (SELECT course_id FROM review WHERE data_origin = 'real' GROUP BY course_id ORDER BY COUNT(*) DESC LIMIT 1)
SELECT r.rating, COUNT(*) AS reviews,
       ROUND(100.0 * COUNT(*) / SUM(COUNT(*)) OVER (), 1) AS pct
FROM review r JOIN top USING (course_id)
WHERE r.data_origin = 'real'
GROUP BY r.rating ORDER BY r.rating DESC;

-- B8 (reviews). Instructors ranked by the average rating of their courses' real reviews (at least 5 reviews)
SELECT u.full_name, COUNT(r.review_id) AS reviews, ROUND(AVG(r.rating), 2) AS avg_rating
FROM instructor i
JOIN users u ON u.user_id = i.user_id
JOIN course_instructor ci ON ci.instructor_id = i.user_id
JOIN review r ON r.course_id = ci.course_id AND r.data_origin = 'real'
GROUP BY u.user_id, u.full_name
HAVING COUNT(r.review_id) >= 5
ORDER BY avg_rating DESC, reviews DESC LIMIT 10;

-- B9 (reviews). Most liked reviews (synthetic likes on real + synthetic reviews)
SELECT r.review_id, r.data_origin, co.title, r.rating, COUNT(rl.user_id) AS likes
FROM review r JOIN course co USING (course_id)
LEFT JOIN review_like rl ON rl.review_id = r.review_id
GROUP BY r.review_id, co.title ORDER BY likes DESC, r.review_id LIMIT 5;
