-- =============================================================================
-- Churn analysis queries
-- Reference SQL for the client churn work. Each query has its own section.
-- =============================================================================


-- -----------------------------------------------------------------------------
-- sc_engagements
-- Staff engagements with clients: who, which client, status and dates.
-- -----------------------------------------------------------------------------
SELECT
  username,
  csid,
  user_status,
  first_name,
  middle_name,
  last_name,
  employment_status,
  category,
  engagement_id,
  client_name,
  shortcode,
  engagement_status,
  engagement_date,
  disengagement_date
FROM reporting.sc_engagements
LIMIT 100;


-- -----------------------------------------------------------------------------
-- NCNS (placeholder): sc_ncns_notices + sc_users
-- NCNS (no call, no show) notices with the staff member's user details.
-- Placeholder: to be refined later.
-- LEFT JOIN keeps notices whose user_id has no match in sc_users.
-- -----------------------------------------------------------------------------
SELECT
  n.notice_id,
  n.user_id,
  n.ncns_at,
  n.ncns_date,
  n.acknowledged_at,
  n.client_id,
  n.client_name AS notice_client_name,
  n.client_shortcode,
  n._loaded_at AS notice_loaded_at,
  u.employee_id,
  u.username,
  u.cloudstaff_email,
  u.first_name,
  u.middle_name,
  u.last_name,
  u.user_status,
  u.employment_status,
  u.entity,
  u.employment_provider,
  u.department_name,
  u.designation_name,
  u.category_name,
  u.class_name,
  u.team_lead_username,
  u.team_champ_username,
  u.ops_manager_username,
  u.shift,
  u.client_name AS user_client_name,
  u._loaded_at AS user_loaded_at
FROM reporting.sc_ncns_notices AS n
LEFT JOIN reporting.sc_users AS u
  ON u.user_id = n.user_id
LIMIT 1000;


SELECT
  n.notice_id,
  n.user_id,
  n.ncns_at,
  n.ncns_date,
  n.acknowledged_at,
  n.client_id,
  n.client_name,
  n.client_shortcode,
  n._loaded_at     AS notice_loaded_at,
  t.tag_date,
  t.tag_type,
  t.tag_status,
  t.tagged_at,
  t._loaded_at     AS tag_loaded_at
FROM reporting.sc_ncns_notices n
LEFT JOIN reporting.sc_ncns_tags_live t
  ON t.user_id = n.user_id
 AND t.tag_date = n.ncns_date
ORDER BY n.ncns_at DESC
LIMIT 100;