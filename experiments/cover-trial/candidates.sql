-- 名前を付けた人ごとの、代表写真の候補（読むだけ。名前・日付・ベクトルは出さない）
-- 1日2枚まで（日によって写りが違うので、多くの日から選ぶ）、顔の大きい順に100枚まで。いまの代表は必ず入れる
COPY (
  WITH f AS (
    SELECT f.id, f.person_id, f.image_id, f.box, f.size_px, f.size_px * f.score AS s, i.is_screenshot,
           COALESCE(i.taken_at, i.file_time, i.created_at AT TIME ZONE 'Asia/Tokyo')::date AS day
    FROM faces f JOIN images i ON i.id = f.image_id
    WHERE f.person_id IS NOT NULL AND f.assigned_by <> 'auto'
  ), cover AS (
    SELECT DISTINCT ON (person_id) id FROM f ORDER BY person_id, s DESC, id
  ), per_day AS (
    SELECT *, row_number() OVER (PARTITION BY person_id, day ORDER BY s DESC, id) AS rn
    FROM f WHERE is_screenshot IS NOT TRUE
  ), top AS (
    SELECT id, row_number() OVER (PARTITION BY person_id ORDER BY s DESC, id) AS rn FROM per_day WHERE rn <= 2
  )
  SELECT f.person_id, f.id, f.image_id,
         round(f.box[1]::numeric, 4), round(f.box[2]::numeric, 4), round(f.box[3]::numeric, 4), round(f.box[4]::numeric, 4),
         f.size_px, (f.id IN (SELECT id FROM cover))::int
  FROM f WHERE f.id IN (SELECT id FROM top WHERE rn <= 100) OR f.id IN (SELECT id FROM cover)
  ORDER BY f.person_id, f.id
) TO STDOUT WITH CSV
