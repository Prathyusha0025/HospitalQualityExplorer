import psycopg2
from flask import Flask, render_template, request, redirect, url_for, flash
from db import get_connection
 
app = Flask(__name__)
app.secret_key = "dev-secret-key-change-for-real-deployment"
 
SCHEMA = "hospital_3nf"
PAGE_SIZE = 50
 
 
def to_number(value):
    """Check a form field looks numeric; return None if blank."""
    if value is None or value == "":
        return None
    try:
        float(value)
    except ValueError:
        raise ValueError(f"'{value}' is not a valid number")
    return value
 
 
# ---------- DB helpers (every function below uses one of these two) ----------
 
def query(sql, params=None, one=False):
    """Run a SELECT. Only passes params when there are some -
    passing an empty tuple still makes psycopg2 parse the SQL for
    %s placeholders, which breaks on a literal % (e.g. ILIKE '%word%')."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        if params:
            cur.execute(sql, params)
        else:
            cur.execute(sql)
        return cur.fetchone() if one else cur.fetchall()
    except psycopg2.Error as e:
        raise RuntimeError(str(e))
    finally:
        conn.close()
 
 
def execute(sql, params=None, unique_error=None):
    """Run an INSERT/UPDATE/DELETE/CALL and commit. Returns rowcount.
    unique_error replaces a UniqueViolation with a clearer message."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        if params:
            cur.execute(sql, params)
        else:
            cur.execute(sql)
        conn.commit()
        return cur.rowcount
    except psycopg2.errors.UniqueViolation:
        conn.rollback()
        raise ValueError(unique_error or "That record already exists")
    except psycopg2.Error as e:
        conn.rollback()
        raise RuntimeError(str(e))
    finally:
        conn.close()
 
 
# ---------- Hospital: create / read / update / delete ----------
 
# Fixed sort options, keyed by URL value - never build ORDER BY from raw
# user input (SQL injection risk).
# Allowed sorting options for the hospital listing.
# All columns are available from the final query alias "p".
# Category sorting uses reported measure counts, not average scores.
SORT_OPTIONS = {
    "name": "p.facility_name, p.facility_id",
    "rating": "p.overall_rating DESC NULLS LAST, p.facility_name",
    "complication": "p.complication_avg DESC, p.facility_name",
    "hcahps": "p.hcahps_avg DESC, p.facility_name",
    "infection": "p.infection_avg DESC, p.facility_name",
    "timely_care": "p.timely_care_avg DESC, p.facility_name",
    "unplanned_visit": "p.unplanned_visit_avg DESC, p.facility_name",
}
 
 
 
def list_hospitals(state=None, page=1, sort="name", search=""):
    """
    Return a paginated hospital list with reported measure counts.
 
    Category counts are calculated before sorting and pagination,
    ensuring that sorting works across all matching hospitals.
 
    The existing *_avg aliases are temporarily retained so that
    index.html continues working without further changes.
    """
    offset = (page - 1) * PAGE_SIZE
    order_by = SORT_OPTIONS.get(sort, SORT_OPTIONS["name"])
 
    
    # Build parameterized filters for state and hospital search.
    # Search matches hospital name, city, or ZIP code.
    # The same filters are used for both total count and pagination.
    conditions = []
    filter_params = []
 
    if state:
        conditions.append("state = %s")
        filter_params.append(state.upper().strip())
 
    if search:
        conditions.append(
            "(facility_name ILIKE %s OR city ILIKE %s "
            "OR zip_code ILIKE %s)"
        )
        search_pattern = f"%{search}%"
        filter_params.extend([search_pattern] * 3)
 
    where_clause = (
        "WHERE " + " AND ".join(conditions)
        if conditions else ""
    )
 
    # Count hospitals matching all active filters.
    total = query(
        f"SELECT COUNT(*) AS c FROM {SCHEMA}.hospital {where_clause}",
        tuple(filter_params),
        one=True,
    )["c"]
 
    # Filter values come before pagination values in the SQL query.
    params = tuple(filter_params) + (PAGE_SIZE, offset)
 
    rows = query(
        f"""
        WITH filtered AS (
            -- First select hospitals matching the state filter.
            SELECT *
            FROM {SCHEMA}.hospital
            {where_clause}
        ),
 
        category_counts AS (
            -- Count reported measures per hospital and category.
            -- These counts are not hospital quality scores.
            SELECT
                mr.facility_id,
 
                COUNT(*) FILTER (
                    WHERE md.dataset_category = 'COMPLICATION'
                ) AS complication_avg,
 
                COUNT(*) FILTER (
                    WHERE md.dataset_category = 'HCAHPS'
                ) AS hcahps_avg,
 
                COUNT(*) FILTER (
                    WHERE md.dataset_category = 'INFECTION'
                ) AS infection_avg,
 
                COUNT(*) FILTER (
                    WHERE md.dataset_category = 'TIMELY_CARE'
                ) AS timely_care_avg,
 
                COUNT(*) FILTER (
                    WHERE md.dataset_category = 'UNPLANNED_VISIT'
                ) AS unplanned_visit_avg
 
            FROM {SCHEMA}.measure_result mr
 
            JOIN filtered f
                ON mr.facility_id = f.facility_id
 
            JOIN {SCHEMA}.measure_definition md
                ON mr.measure_id = md.measure_id
 
            GROUP BY mr.facility_id
        ),
 
        enriched AS (
            -- Include hospitals even when they have no measure results.
            -- Display zero instead of NULL for missing counts.
            SELECT
                f.*,
                COALESCE(c.complication_avg, 0) AS complication_avg,
                COALESCE(c.hcahps_avg, 0) AS hcahps_avg,
                COALESCE(c.infection_avg, 0) AS infection_avg,
                COALESCE(c.timely_care_avg, 0) AS timely_care_avg,
                COALESCE(c.unplanned_visit_avg, 0) AS unplanned_visit_avg
 
            FROM filtered f
 
            LEFT JOIN category_counts c
                ON f.facility_id = c.facility_id
        )
 
        -- Sort all matching hospitals before selecting a page.
        SELECT p.*
        FROM enriched p
        ORDER BY {order_by}, p.facility_id
        LIMIT %s OFFSET %s
        """,
        params,
    )
 
    return rows, total
 
 
def list_hospitals_ranked(page=1):
    """Same as list_hospitals, ordered by overall_rating for the manage page."""
    offset = (page - 1) * PAGE_SIZE
    total = query(f"SELECT COUNT(*) AS c FROM {SCHEMA}.hospital", one=True)["c"]
    rows = query(
        f"""SELECT * FROM {SCHEMA}.hospital
            ORDER BY overall_rating DESC NULLS LAST, facility_name
            LIMIT %s OFFSET %s""",
        (PAGE_SIZE, offset),
    )
    return rows, total
 
 
def get_hospital(facility_id):
    return query(f"SELECT * FROM {SCHEMA}.hospital WHERE facility_id = %s", (facility_id,), one=True)
 
 
def create_hospital(data):
    required = ["facility_id", "facility_name", "state"]
    missing = [f for f in required if not data.get(f)]
    if missing:
        raise ValueError(f"Missing required field(s): {', '.join(missing)}")
    
    # Keep demonstration records separate from the original CMS data.
    # Only temporary hospital IDs beginning with TEST_ can be created.
    facility_id = data["facility_id"].strip()
 
    if not facility_id.startswith("TEST_"):
        raise ValueError(
            "New hospitals must have a facility ID starting with TEST_. "
            "Example: TEST_002"
        )
 
    execute(
        f"""
        INSERT INTO {SCHEMA}.hospital
            (facility_id, facility_name, address, city, state, zip_code, county,
             telephone_number, hospital_type, hospital_ownership,
             emergency_services, birthing_friendly, overall_rating, overall_rating_footnote)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (data["facility_id"], data["facility_name"], data.get("address"),
         data.get("city"), data["state"], data.get("zip_code"), data.get("county"),
         data.get("telephone_number"), data.get("hospital_type"), data.get("hospital_ownership"),
         data.get("emergency_services"), data.get("birthing_friendly"),
         data.get("overall_rating"), data.get("overall_rating_footnote")),
        unique_error=f"A hospital with facility_id {data['facility_id']} already exists",
    )
 
def update_hospital_rating(facility_id, overall_rating):
    """Update the overall rating of temporary test hospitals only."""
 
    # Protect original CMS hospital ratings from accidental changes.
    if not facility_id.startswith("TEST_"):
        raise ValueError(
            "Only test hospitals (IDs starting with TEST_) can be updated."
        )
 
    # Validate that the rating is between 1 and 5, if provided.
    if overall_rating is not None:
        try:
            rating = int(overall_rating)
        except (ValueError, TypeError):
            raise ValueError("Overall rating must be a whole number from 1 to 5.")
 
        if not 1 <= rating <= 5:
            raise ValueError("Overall rating must be between 1 and 5.")
    else:
        rating = None
 
    # Update the rating only after validation.
    rowcount = execute(
        f"""
        UPDATE {SCHEMA}.hospital
        SET overall_rating = %s
        WHERE facility_id = %s
        """,
        (rating, facility_id)
    )
 
    if rowcount == 0:
        raise ValueError(f"No hospital found with facility_id {facility_id}")
 
 
def delete_hospital(facility_id):
    """Delete a hospital and its related records, subject to FK constraints.
 
    Only temporary test hospitals are allowed to be deleted.
    """
    # Safety check: Only allow deletion of temporary test hospitals.
    # This prevents accidental deletion of original CMS hospital records.
    if not facility_id.startswith("TEST_"):
        raise ValueError(
            "Deletion is restricted to test hospitals (IDs starting with TEST_)."
        )
 
    """Cascades to quality groups, HVBP scores, and every measure_result
    (which itself cascades to whichever detail table it belongs to)."""
    rowcount = execute(f"DELETE FROM {SCHEMA}.hospital WHERE facility_id = %s", (facility_id,))
    if rowcount == 0:
        raise ValueError(f"No hospital found with facility_id {facility_id}")
 
 
# ---------- Hospital detail page: read across several tables ----------
 
def get_hospital_results(facility_id):
    return query(
        f"""
        SELECT mr.result_id, mr.score, mr.comparison,
               md.measure_name, md.dataset_category,
               rp.start_date, rp.end_date,
               h.star_rating,
               c.denominator AS comp_denominator,
               t.sample AS timely_sample,
               u.number_of_patients, u.number_of_patients_returned
        FROM {SCHEMA}.measure_result mr
        JOIN {SCHEMA}.measure_definition md ON mr.measure_id = md.measure_id
        JOIN {SCHEMA}.reporting_period rp ON mr.period_id = rp.period_id
        LEFT JOIN {SCHEMA}.hcahps_detail h ON mr.result_id = h.result_id
        LEFT JOIN {SCHEMA}.complication_detail c ON mr.result_id = c.result_id
        LEFT JOIN {SCHEMA}.timely_care_detail t ON mr.result_id = t.result_id
        LEFT JOIN {SCHEMA}.unplanned_visit_detail u ON mr.result_id = u.result_id
        WHERE mr.facility_id = %s
        ORDER BY md.dataset_category, md.measure_name
        """,
        (facility_id,),
    )
 
 
def get_hospital_quality_groups(facility_id):
    return query(f"SELECT * FROM {SCHEMA}.hospital_quality_group WHERE facility_id = %s ORDER BY group_code",
                 (facility_id,))
 
 
def get_hospital_hvbp(facility_id):
    return query(f"SELECT * FROM {SCHEMA}.hvbp_score WHERE facility_id = %s ORDER BY fiscal_year DESC",
                 (facility_id,))
 
 
def get_hospital_avg_score(facility_id):
    """One average score per category (categories use incompatible
    scoring grids, so they're never blended). Fails quietly if the
    SQL function isn't present."""
    try:
        return query(f"SELECT * FROM {SCHEMA}.hospital_avg_score_by_category(%s)", (facility_id,))
    except RuntimeError:
        return []
 
 
def get_state_avg_rating(state):
    """Calls avg_hospital_rating_by_state. Raises RuntimeError (via
    query()) if the state code has no hospitals - the function itself
    raises a SQL exception for that."""
    row = query(f"SELECT {SCHEMA}.avg_hospital_rating_by_state(%s) AS avg_rating", (state,), one=True)
    return row["avg_rating"] if row else None
 
 
# ---------- Lookup lists, for form dropdowns ----------
 
def list_measures():
    return query(f"SELECT * FROM {SCHEMA}.measure_definition ORDER BY dataset_category, measure_name")
 
 
def list_periods():
    return query(f"SELECT * FROM {SCHEMA}.reporting_period ORDER BY start_date DESC")
 
 
def get_measure(measure_id):
    return query(f"SELECT * FROM {SCHEMA}.measure_definition WHERE measure_id = %s", (measure_id,), one=True)
 
 
# ---------- measure_result + its detail row: create / update / delete ----------
 
def add_measure_result(facility_id, measure_id, period_id, score, comparison, footnote, detail):
    
    # Safety check: Only allow new measurement results for test hospitals.
    # This protects the original CMS dataset during CRUD demonstrations.
    if not facility_id or not facility_id.startswith("TEST_"):
        raise ValueError(
            "Measure results can only be added to test hospitals "
            "(IDs starting with TEST_)."
        )
 
    """Calls the add_measure_result procedure (validates existence +
    score), then inserts the matching detail row. Multi-statement
    transaction, so it manages its own connection instead of using
    query()/execute()."""
    measure = get_measure(measure_id)
    if not measure:
        raise ValueError(f"measure_id {measure_id} does not exist")
    category = measure["dataset_category"]
 
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(f"CALL {SCHEMA}.add_measure_result(%s, %s, %s, %s, %s, %s)",
                    (facility_id, measure_id, period_id, score, comparison, footnote))
        cur.execute(
            f"""SELECT result_id FROM {SCHEMA}.measure_result
                WHERE facility_id = %s AND measure_id = %s AND period_id = %s
                ORDER BY result_id DESC LIMIT 1""",
            (facility_id, measure_id, period_id),
        )
        result_id = cur.fetchone()["result_id"]
 
        if category == "HCAHPS":
            cur.execute(
                f"""INSERT INTO {SCHEMA}.hcahps_detail (result_id, star_rating, answer_percent, completed_surveys)
                    VALUES (%s, %s, %s, %s)""",
                (result_id, detail.get("star_rating"), detail.get("answer_percent"), detail.get("completed_surveys")),
            )
        elif category == "COMPLICATION":
            cur.execute(
                f"""INSERT INTO {SCHEMA}.complication_detail (result_id, denominator, lower_estimate, higher_estimate)
                    VALUES (%s, %s, %s, %s)""",
                (result_id, detail.get("denominator"), detail.get("lower_estimate"), detail.get("higher_estimate")),
            )
        elif category == "TIMELY_CARE":
            cur.execute(f"INSERT INTO {SCHEMA}.timely_care_detail (result_id, sample) VALUES (%s, %s)",
                        (result_id, detail.get("sample")))
        elif category == "UNPLANNED_VISIT":
            cur.execute(
                f"""INSERT INTO {SCHEMA}.unplanned_visit_detail
                    (result_id, denominator, lower_estimate, higher_estimate, number_of_patients, number_of_patients_returned)
                    VALUES (%s, %s, %s, %s, %s, %s)""",
                (result_id, detail.get("denominator"), detail.get("lower_estimate"), detail.get("higher_estimate"),
                 detail.get("number_of_patients"), detail.get("number_of_patients_returned")),
            )
        elif category != "INFECTION":  # INFECTION has no detail table in this schema
            raise ValueError(f"Unknown measure category: {category}")
 
        conn.commit()
        return result_id
    except psycopg2.Error as e:
        conn.rollback()
        raise RuntimeError(f"Could not add measure result: {e}")
    finally:
        conn.close()
 
 
 
def update_measure_result_score(result_id, score):
    """Update a measure score only if it belongs to a test hospital."""
 
    # Check which hospital owns this measurement.
    result = query(
        f"""
        SELECT facility_id
        FROM {SCHEMA}.measure_result
        WHERE result_id = %s
        """,
        (result_id,),
        one=True
    )
 
    if not result:
        raise ValueError(f"No measure result found with ID {result_id}")
 
    # Prevent changes to original CMS measurement records.
    if not result["facility_id"].startswith("TEST_"):
        raise ValueError(
            "Only measure results belonging to test hospitals can be updated."
        )
 
    # Update the measurement after validating its hospital.
    execute(
        f"""
        UPDATE {SCHEMA}.measure_result
        SET score = %s
        WHERE result_id = %s
        """,
        (score, result_id)
    )
 
 
 
def delete_measure_result(result_id):
    """Delete a measure result only if it belongs to a test hospital."""
 
    # Find the hospital associated with this measurement.
    # This checks PostgreSQL rather than trusting the webpage.
    result = query(
        f"""
        SELECT facility_id
        FROM {SCHEMA}.measure_result
        WHERE result_id = %s
        """,
        (result_id,),
        one=True
    )
 
    if not result:
        raise ValueError(f"No measure result found with ID {result_id}")
 
    # Protect measurement records belonging to original CMS hospitals.
    if not result["facility_id"].startswith("TEST_"):
        raise ValueError(
            "Only measure results belonging to test hospitals can be deleted."
        )
 
    # Delete the result only after confirming it belongs to a test hospital.
    execute(
        f"DELETE FROM {SCHEMA}.measure_result WHERE result_id = %s",
        (result_id,)
    )
 
 
# ---------- hospital_quality_group: create / delete ----------
 
def add_quality_group(facility_id, group_code, measure_count, facility_measure_count,
                       better_count, no_different_count, worse_count):
    
    # Safety check: Only allow new quality groups for test hospitals.
    # This prevents changes to original CMS hospital records.
    if not facility_id.startswith("TEST_"):
        raise ValueError(
            "Quality groups can only be added to test hospitals (IDs starting with TEST_)."
        )
 
    execute(
        f"""
        INSERT INTO {SCHEMA}.hospital_quality_group
            (facility_id, group_code, measure_count, facility_measure_count,
             better_count, no_different_count, worse_count)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        """,
        (facility_id, group_code, measure_count, facility_measure_count,
         better_count, no_different_count, worse_count),
        unique_error=f"Group {group_code} already exists for hospital {facility_id}",
    )
 
 
 
def delete_quality_group(facility_id, group_code):
    """Delete quality groups belonging to temporary test hospitals only."""
 
    # Protect original CMS quality-group records.
    if not facility_id.startswith("TEST_"):
        raise ValueError(
            "Only quality groups belonging to test hospitals can be deleted."
        )
 
    # Delete the matching quality group for the test hospital.
    rowcount = execute(
        f"""
        DELETE FROM {SCHEMA}.hospital_quality_group
        WHERE facility_id = %s AND group_code = %s
        """,
        (facility_id, group_code)
    )
 
    if rowcount == 0:
        raise ValueError("No matching quality group found")
 
 
# ---------- Analysis queries ----------
 
def analysis_avg_score_by_hospital():
    """
    Show reported measure counts for the 10 hospitals
    with the most measurement records.
 
    Counts are used instead of average scores because CMS measures
    within the same category may have different units and scales.
 
    The function name and *_avg aliases are retained temporarily
    to avoid breaking the existing Analysis page.
    """
    return query(
        f"""
        WITH top_hospitals AS (
            -- Select the 10 hospitals with the most reported results.
            SELECT facility_id, COUNT(*) AS n
            FROM {SCHEMA}.measure_result
            GROUP BY facility_id
            ORDER BY n DESC, facility_id
            LIMIT 10
        )
 
        SELECT
            h.facility_name,
 
            COUNT(*) FILTER (
                WHERE md.dataset_category = 'COMPLICATION'
            ) AS complication_avg,
 
            COUNT(*) FILTER (
                WHERE md.dataset_category = 'HCAHPS'
            ) AS hcahps_avg,
 
            COUNT(*) FILTER (
                WHERE md.dataset_category = 'INFECTION'
            ) AS infection_avg,
 
            COUNT(*) FILTER (
                WHERE md.dataset_category = 'TIMELY_CARE'
            ) AS timely_care_avg,
 
            COUNT(*) FILTER (
                WHERE md.dataset_category = 'UNPLANNED_VISIT'
            ) AS unplanned_visit_avg
 
        FROM top_hospitals th
 
        JOIN {SCHEMA}.hospital h
            ON h.facility_id = th.facility_id
 
        JOIN {SCHEMA}.measure_result mr
            ON mr.facility_id = th.facility_id
 
        JOIN {SCHEMA}.measure_definition md
            ON mr.measure_id = md.measure_id
 
        GROUP BY h.facility_id, h.facility_name
 
        -- Display the selected hospitals alphabetically.
        ORDER BY h.facility_name
        """
    )
 
def analysis_top_rated_hospitals():
    return query(
        f"""SELECT facility_name, state, overall_rating FROM {SCHEMA}.hospital
            WHERE overall_rating IS NOT NULL
            ORDER BY overall_rating DESC, facility_name
            LIMIT 10"""
    )
 
 
def analysis_hvbp_ranking():
    return query(
        f"""
        SELECT h.facility_name, v.fiscal_year,
               CASE WHEN v.total_performance_score ~ '^-?[0-9]+(\\.[0-9]+)?$'
                    THEN v.total_performance_score::NUMERIC END AS total_performance_score
        FROM {SCHEMA}.hvbp_score v
        JOIN {SCHEMA}.hospital h ON v.facility_id = h.facility_id
        ORDER BY total_performance_score DESC NULLS LAST
        LIMIT 10
        """
    )
 
 
def analysis_worse_than_national():
    return query(
        f"""
        SELECT h.facility_name, md.measure_name, mr.score, mr.comparison
        FROM {SCHEMA}.measure_result mr
        JOIN {SCHEMA}.hospital h ON mr.facility_id = h.facility_id
        JOIN {SCHEMA}.measure_definition md ON mr.measure_id = md.measure_id
        WHERE mr.comparison ILIKE '%worse%'
        ORDER BY h.facility_name
        LIMIT 10
        """
    )
 
 
def analysis_hcahps_star_ratings(sort="desc"):
    """One row per hospital, one column per HCAHPS measure - built in
    Python since the measure names (and how many there are) come from
    the data itself, not a small fixed set like the other categories.
    Picks the 10 hospitals reporting the most star ratings. Column
    headers drop the repeated '- star rating' suffix to keep them
    short. Rows are ordered by each hospital's own average rating.
    Returns (rows, column_names)."""
    rows = query(
        f"""
        WITH top_hospitals AS (
            SELECT mr.facility_id, COUNT(*) AS n
            FROM {SCHEMA}.hcahps_detail hd
            JOIN {SCHEMA}.measure_result mr ON hd.result_id = mr.result_id
            WHERE hd.star_rating ~ '^[0-9]+$'
            GROUP BY mr.facility_id
            ORDER BY n DESC
            LIMIT 10
        )
        SELECT h.facility_name, md.measure_name, hd.star_rating::INT AS star_rating
        FROM top_hospitals th
        JOIN {SCHEMA}.hospital h ON h.facility_id = th.facility_id
        JOIN {SCHEMA}.measure_result mr ON mr.facility_id = th.facility_id
        JOIN {SCHEMA}.hcahps_detail hd ON hd.result_id = mr.result_id
        JOIN {SCHEMA}.measure_definition md ON mr.measure_id = md.measure_id
        WHERE hd.star_rating ~ '^[0-9]+$'
        ORDER BY h.facility_name, md.measure_name
        """
    )
    for r in rows:
        r["measure_name"] = r["measure_name"].replace(" - star rating", "")
    by_hospital = {}
    columns = set()
    for r in rows:
        by_hospital.setdefault(r["facility_name"], {})[r["measure_name"]] = r["star_rating"]
        columns.add(r["measure_name"])
    columns = sorted(columns)
    table = []
    for name, scores in by_hospital.items():
        avg = sum(scores.values()) / len(scores) if scores else 0
        table.append({"facility_name": name, "scores": scores, "avg_rating": round(avg, 2)})
    table.sort(key=lambda r: r["avg_rating"], reverse=(sort != "asc"))
    return table, columns
 
 
# ---------- Flask routes ----------
 
 
@app.route("/")
def index():
    # Read the hospital search term from the URL.
    # It will be used to search by name, city, or ZIP code.
    search = request.args.get("search", "").strip()
 
    # Keep existing state filtering and sorting.
    state = request.args.get("state") or None
    page = request.args.get("page", "1")
    sort = request.args.get("sort", "name")
 
    if sort not in SORT_OPTIONS:
        sort = "name"
 
    try:
        page = max(1, int(page))
    except ValueError:
        page = 1
 
    try:
        # Pass the search term to the hospital query.
        hospitals, total = list_hospitals(
            state=state,
            page=page,
            sort=sort,
            search=search
        )
    except RuntimeError as e:
        flash(str(e), "error")
        hospitals, total = [], 0
 
    total_pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
 
    rating_state = request.args.get("rating_state")
    state_avg_rating = None
    if rating_state:
        try:
            state_avg_rating = get_state_avg_rating(rating_state)
        except RuntimeError as e:
            flash(str(e), "error")
 
    # Pass search back to HTML so the input retains its value.
    return render_template(
        "index.html",
        hospitals=hospitals,
        state=state,
        search=search,
        page=page,
        total_pages=total_pages,
        total=total,
        sort=sort,
        rating_state=rating_state,
        state_avg_rating=state_avg_rating,
    )
 
 
@app.route("/manage")
def manage():
    """Ranked by rating. Only page that can delete a hospital."""
    page = request.args.get("page", "1")
    try:
        page = max(1, int(page))
    except ValueError:
        page = 1
    try:
        hospitals, total = list_hospitals_ranked(page=page)
    except RuntimeError as e:
        flash(str(e), "error")
        hospitals, total = [], 0
    total_pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    return render_template("manage.html", hospitals=hospitals,
                            page=page, total_pages=total_pages, total=total)
 
 
@app.route("/hospital/<facility_id>")
def hospital_detail(facility_id):
    try:
        hospital = get_hospital(facility_id)
        if not hospital:
            flash(f"No hospital found with facility_id {facility_id}", "error")
            return redirect(url_for("index"))
        results = get_hospital_results(facility_id)
        quality_groups = get_hospital_quality_groups(facility_id)
        hvbp = get_hospital_hvbp(facility_id)
        avg_score = get_hospital_avg_score(facility_id)
    except RuntimeError as e:
        flash(str(e), "error")
        return redirect(url_for("index"))
    return render_template("hospital_detail.html", hospital=hospital, results=results,
                            quality_groups=quality_groups, hvbp=hvbp, avg_score=avg_score)
 
 
@app.route("/hospital/new", methods=["GET", "POST"])
def hospital_new():
    if request.method == "POST":
        data = {
            "facility_id": request.form.get("facility_id", "").strip(),
            "facility_name": request.form.get("facility_name", "").strip(),
            "address": request.form.get("address") or None,
            "city": request.form.get("city") or None,
            "state": request.form.get("state", "").strip().upper(),
            "zip_code": request.form.get("zip_code") or None,
            "county": request.form.get("county") or None,
            "telephone_number": request.form.get("telephone_number") or None,
            "hospital_type": request.form.get("hospital_type") or None,
            "hospital_ownership": request.form.get("hospital_ownership") or None,
            "emergency_services": request.form.get("emergency_services") or None,
            "birthing_friendly": request.form.get("birthing_friendly") or None,
        }
        try:
            rating = request.form.get("overall_rating") or None
            if rating is not None and not (1 <= int(rating) <= 5):
                raise ValueError("overall_rating must be between 1 and 5")
            data["overall_rating"] = rating
            data["overall_rating_footnote"] = request.form.get("overall_rating_footnote") or None
            create_hospital(data)
            flash(f"Hospital {data['facility_id']} created.", "success")
            return redirect(url_for("index"))
        except (ValueError, RuntimeError) as e:
            flash(str(e), "error")
    return render_template("hospital_form.html")
 
 
@app.route("/hospital/<facility_id>/edit", methods=["POST"])
def hospital_edit(facility_id):
    try:
        rating = request.form.get("overall_rating") or None
        update_hospital_rating(facility_id, rating)
        flash(f"Updated rating for {facility_id}.", "success")
    except (ValueError, RuntimeError) as e:
        flash(str(e), "error")
    return redirect(url_for("hospital_detail", facility_id=facility_id))
 
 
@app.route("/hospital/<facility_id>/delete", methods=["POST"])
def hospital_delete(facility_id):
    try:
        delete_hospital(facility_id)
        flash(f"Hospital {facility_id} deleted.", "success")
    except (ValueError, RuntimeError) as e:
        flash(str(e), "error")
    return redirect(url_for("index"))
 
 
@app.route("/result/new", methods=["GET", "POST"])
def result_new():
    if request.method == "POST":
        facility_id = request.form.get("facility_id")
        measure_id = request.form.get("measure_id")
        period_id = request.form.get("period_id")
        comparison = request.form.get("comparison") or None
 
        try:
            score = to_number(request.form.get("score"))
            detail = {
                "star_rating": request.form.get("star_rating") or None,
                "answer_percent": to_number(request.form.get("answer_percent")),
                "completed_surveys": to_number(request.form.get("completed_surveys")),
                "denominator": to_number(request.form.get("denominator")),
                "lower_estimate": to_number(request.form.get("lower_estimate")),
                "higher_estimate": to_number(request.form.get("higher_estimate")),
                "sample": to_number(request.form.get("sample")),
                "number_of_patients": to_number(request.form.get("number_of_patients")),
                "number_of_patients_returned": to_number(request.form.get("number_of_patients_returned")),
            }
            add_measure_result(facility_id, measure_id, period_id, score, comparison, None, detail)
            flash("Measure result added.", "success")
            return redirect(url_for("hospital_detail", facility_id=facility_id))
        except (ValueError, RuntimeError) as e:
            flash(str(e), "error")
 
    
    # Show only temporary test hospitals in the Add Measure Result dropdown.
    # This keeps CRUD demonstrations separate from the original CMS data.
    hospitals = query(
        f"""
        SELECT facility_id, facility_name
        FROM {SCHEMA}.hospital
        WHERE facility_id LIKE 'TEST\\_%' ESCAPE '\\'
        ORDER BY facility_name
        """
    )
 
    measures = list_measures()
    periods = list_periods()
    return render_template("result_form.html", hospitals=hospitals, measures=measures, periods=periods)
 
 
@app.route("/result/<int:result_id>/edit", methods=["POST"])
def result_edit(result_id):
    facility_id = request.form.get("facility_id")
    try:
        score = to_number(request.form.get("score"))
        update_measure_result_score(result_id, score)
        flash(f"Result {result_id} updated.", "success")
    except (ValueError, RuntimeError) as e:
        flash(str(e), "error")
    return redirect(url_for("hospital_detail", facility_id=facility_id))
 
 
@app.route("/result/<int:result_id>/delete", methods=["POST"])
def result_delete(result_id):
    facility_id = request.form.get("facility_id")
    try:
        delete_measure_result(result_id)
        flash(f"Result {result_id} deleted.", "success")
    except (ValueError, RuntimeError) as e:
        flash(str(e), "error")
    return redirect(url_for("hospital_detail", facility_id=facility_id))
 
 
@app.route("/quality-group/new", methods=["POST"])
def quality_group_new():
    facility_id = request.form.get("facility_id")
    try:
        add_quality_group(
            facility_id,
            request.form.get("group_code"),
            to_number(request.form.get("measure_count")),
            to_number(request.form.get("facility_measure_count")),
            to_number(request.form.get("better_count")),
            to_number(request.form.get("no_different_count")),
            to_number(request.form.get("worse_count")),
        )
        flash("Quality group added.", "success")
    except (ValueError, RuntimeError) as e:
        flash(str(e), "error")
    return redirect(url_for("hospital_detail", facility_id=facility_id))
 
 
@app.route("/quality-group/<facility_id>/<group_code>/delete", methods=["POST"])
def quality_group_delete(facility_id, group_code):
    try:
        delete_quality_group(facility_id, group_code)
        flash("Quality group deleted.", "success")
    except (ValueError, RuntimeError) as e:
        flash(str(e), "error")
    return redirect(url_for("hospital_detail", facility_id=facility_id))
 
 
@app.route("/analysis")
def analysis():
    hcahps_columns = []
    hcahps_sort = request.args.get("hcahps_sort", "desc")
    if hcahps_sort not in ("asc", "desc"):
        hcahps_sort = "desc"
    try:
        hcahps_rows, hcahps_columns = analysis_hcahps_star_ratings(sort=hcahps_sort)
        data = {
            "avg_score_by_hospital": analysis_avg_score_by_hospital(),
            "top_rated": analysis_top_rated_hospitals(),
            "hvbp_ranking": analysis_hvbp_ranking(),
            "worse_than_national": analysis_worse_than_national(),
            "hcahps_stars": hcahps_rows,
        }
    except RuntimeError as e:
        flash(str(e), "error")
        data = {}
    return render_template("analysis.html", data=data, hcahps_columns=hcahps_columns, hcahps_sort=hcahps_sort)
 
 
if __name__ == "__main__":
    app.run(debug=True)
 
