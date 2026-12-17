-- This is the only document read in the search path. Scope the rows before ranking.
WITH candidates AS (
    SELECT d.doc_id, d.title, d.body,
        CASE
            WHEN EXISTS (
                SELECT 1 FROM memberships AS m
                WHERE m.user_id = u.user_id AND m.role = d.required_role
            ) THEN 'role:' || d.required_role
            WHEN EXISTS (
                SELECT 1 FROM grants AS g
                WHERE g.user_id = u.user_id AND g.doc_id = d.doc_id
                  AND g.starts <= :at AND :at < g.ends
            ) THEN 'temporary'
        END AS basis
    FROM users AS u CROSS JOIN documents AS d
    WHERE u.user_id = :user AND u.enabled = 1
)
SELECT doc_id, title, body, basis FROM candidates WHERE basis IS NOT NULL;
