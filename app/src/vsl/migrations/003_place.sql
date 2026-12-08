-- 位置情報から決めた都道府県・州と国（日本語名。ADR 0024）。座標は外部に送らず、CPU機の中で決める
ALTER TABLE images ADD COLUMN place_country text;
ALTER TABLE images ADD COLUMN place_admin1 text;
