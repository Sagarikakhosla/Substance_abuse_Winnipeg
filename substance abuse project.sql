CREATE TABLE substance_use_raw (
    incident_number   BIGINT,
    dispatch_date      TEXT,
    patient_number      BIGINT,
    age                 TEXT,
    gender              TEXT,
    substance           TEXT,
    ward                TEXT,
    neighbourhood_id    TEXT,
    neighbourhood       TEXT
);

CREATE TABLE naloxone_raw (
    id                  TEXT,
    incident_number     BIGINT,
    dispatch_date       TEXT,
    patient_number      BIGINT,
    age                 TEXT,
    gender              TEXT,
    ward                TEXT,
    neighbourhood_id    TEXT,
    neighbourhood       TEXT,
    naloxone_admin      INTEGER
);

--data cleaning
-- null handling

UPDATE substance_use_raw
SET ward = 'Unmapped'
WHERE ward IS NULL;

UPDATE substance_use_raw
SET neighbourhood = 'Unmapped'
WHERE neighbourhood IS NULL;

UPDATE substance_use_raw
SET neighbourhood_id = 'UNK000'
WHERE neighbourhood_id IS NULL;

UPDATE substance_use_raw
SET age = 'Unknown'
WHERE age IS NULL;

UPDATE substance_use_raw
SET gender = 'Unknown'
WHERE gender IS NULL;

UPDATE substance_use_raw
SET substance = 'Unknown'
WHERE substance IS NULL;

UPDATE naloxone_raw SET ward = 'Unmapped' WHERE ward IS NULL;
UPDATE naloxone_raw SET neighbourhood = 'Unmapped' WHERE neighbourhood IS NULL;
UPDATE naloxone_raw SET neighbourhood_id = 'UNK000' WHERE neighbourhood_id IS NULL;
UPDATE naloxone_raw SET age = 'Unknown' WHERE age IS NULL;

-- duplicates
SELECT incident_number, patient_number, substance, COUNT(*)
FROM substance_use_raw
GROUP BY incident_number, patient_number, substance
HAVING COUNT(*) > 1;

--extracting season, year
ALTER TABLE substance_use_raw
  ADD COLUMN year INT, 
  ADD COLUMN month INT, 
  ADD COLUMN hour INT,
  ADD COLUMN day_of_week TEXT, 
  ADD COLUMN season TEXT;

UPDATE substance_use_raw SET
  year = EXTRACT(YEAR FROM dispatch_ts),
  month = EXTRACT(MONTH FROM dispatch_ts),
  hour = EXTRACT(HOUR FROM dispatch_ts),
  day_of_week = TRIM(TO_CHAR(dispatch_ts, 'Day')),
  season = CASE
    WHEN EXTRACT(MONTH FROM dispatch_ts) IN (12,1,2) THEN 'Winter'
    WHEN EXTRACT(MONTH FROM dispatch_ts) IN (3,4,5)  THEN 'Spring'
    WHEN EXTRACT(MONTH FROM dispatch_ts) IN (6,7,8)  THEN 'Summer'
    ELSE 'Fall' END;

	
--queries
SELECT
  (SELECT COUNT(*) FROM substance_use_raw) AS total_incidents,
  (SELECT SUM(naloxone_admin) FROM naloxone_raw) AS total_naloxone;

--year on year
WITH yearly AS (
  SELECT EXTRACT(YEAR FROM dispatch_ts)::int AS year, COUNT(*) AS incidents
  FROM substance_use_raw
  GROUP BY year
),
with_prev AS (
  SELECT year, incidents,
         LAG(incidents) OVER (ORDER BY year) AS prev_year
  FROM yearly
)
SELECT year, incidents, prev_year,
       incidents - prev_year AS change,
       ROUND(100.0 * (incidents - prev_year) / NULLIF(prev_year, 0), 1) AS pct_change
FROM with_prev
ORDER BY year;

--monthly trend by substance
SELECT month, substance, count(*) as incidents
from substance_use_raw
group by month, substance;

--substance percentage
SELECT substance, COUNT(*) AS incidents,
       ROUND(100.0 * COUNT(*) / SUM(COUNT(*)) OVER (), 1) AS pct
FROM substance_use_raw
GROUP BY substance ORDER BY incidents DESC;

--where page 2
SELECT neighbourhood_id, neighbourhood, COUNT(*) AS incidents
FROM substance_use_raw
WHERE neighbourhood <> 'Unmapped'
GROUP BY neighbourhood_id, neighbourhood
ORDER BY incidents DESC;

--naloxone used per neighbourhood
SELECT neighbourhood_id, neighbourhood,
       COUNT(*) AS events, SUM(naloxone_admin) AS naloxone_total
FROM naloxone_raw
WHERE neighbourhood <> 'Unmapped'
GROUP BY neighbourhood_id, neighbourhood
ORDER BY naloxone_total DESC;



CREATE OR REPLACE VIEW v_neighbourhood_severity AS
WITH opioid AS (
  SELECT neighbourhood_id, COUNT(*) AS opioid_incidents
  FROM substance_use_raw
  WHERE substance = 'Opioids' AND neighbourhood_id <> 'UNK000'
  GROUP BY neighbourhood_id
),
nal AS (
  SELECT neighbourhood_id, MAX(neighbourhood) AS neighbourhood,
         SUM(naloxone_admin) AS naloxone_total
  FROM naloxone_raw
  WHERE neighbourhood_id <> 'UNK000'
  GROUP BY neighbourhood_id
)
SELECT n.neighbourhood_id, n.neighbourhood, n.naloxone_total,
       o.opioid_incidents,
       ROUND(n.naloxone_total::numeric / NULLIF(o.opioid_incidents, 0), 2)
         AS naloxone_per_opioid_incident
FROM nal n LEFT JOIN opioid o USING (neighbourhood_id);


-- dropping the existing view and creating a view with top 10 neighbourhoods, pooling the rest together

CREATE VIEW v_naloxone_top10 AS
WITH totals AS (
  SELECT neighbourhood, SUM(naloxone_admin) AS total_doses
  FROM naloxone_raw
  WHERE neighbourhood <> 'Unmapped'
  GROUP BY neighbourhood
),
ranked AS (
  SELECT neighbourhood, total_doses,
         RANK() OVER (ORDER BY total_doses DESC) AS rnk
  FROM totals
),
labelled AS (
  SELECT CASE WHEN rnk <= 10 THEN neighbourhood
              ELSE 'All other neighbourhoods' END AS area,
         total_doses
  FROM ranked
)
SELECT area,
       SUM(total_doses) AS total_doses,
       ROUND(100.0 * SUM(total_doses) / SUM(SUM(total_doses)) OVER (), 1) AS pct_of_mapped_total
FROM labelled
GROUP BY area
ORDER BY (area = 'All other neighbourhoods'), total_doses DESC;
