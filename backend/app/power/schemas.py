from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field

Category = Literal["available_now", "below_threshold", "needs_verification", "excluded"]


class SitePowerOut(BaseModel):
    category: Category
    available_kw: float | None = Field(description="Exact kW a new user can draw today")
    available_basis: Literal["listing", "installed_connection", "fuse_at_400v"] | None = Field(
        default=None,
        description="'listing' = stated as free today; 'installed_connection' = the stated connection of a vacant "
        "unit, counted as available by a curator; 'fuse_at_400v' = the same from a fuse rating, converted at "
        "400 V and cos φ 0.95",
    )
    blocks_today: int | None = Field(description="Full 100 kW blocks today; 0 when below threshold")
    connection_kw: float | None = Field(description="Total connection/transformer size, if stated")
    fuse_amps: int | None
    expansion_mentioned: bool
    expansion_mode: Literal["to", "by"] | None = Field(description="'to' = new total, 'by' = increase")
    expansion_amount_kw: float | None = Field(description="The expansion figure as written")
    expansion_potential_kw: float | None = Field(description="Total after expansion")
    expansion_blocks: int | None
    expansion_timing: str | None
    expansion_conditions: str | None
    evidence_sentence: str | None
    classified_at: datetime
    extractor_version: str
    verified_kw: float | None
    verified_at: datetime | None
    verified_note: str | None


class SiteOut(BaseModel):
    id: int
    rank: int | None = Field(default=None, description="Position in the ranking (ranking endpoint only)")
    address: str | None
    city: str | None
    lat: float | None
    lon: float | None
    geo_precision: str | None
    property_types: list[str]
    is_industrial: bool
    deal_type: str
    size_min_m2: float | None
    size_max_m2: float | None
    area_name: str | None = Field(default=None, description="District or area as written by the source")
    landlord: str | None = Field(default=None, description="Landlord or seller, from the newest listing that names one")
    published_on: date | None = Field(default=None, description="Newest listing's publication date, when known")
    summary: str | None = Field(default=None, description="Short power summary (English), when curated")
    note: str | None = Field(default=None, description="Reviewer's assessment (English), when curated")
    listing_count: int
    url: str | None = Field(description="First listing's URL")
    sources: list[str]
    is_sample: bool = Field(description="True when every listing is synthetic sample data")
    power: SitePowerOut | None
    power_flags: list[str] = Field(default=[], description="The team's sheet flags, e.g. transformer, HV, datacenter")
    todo: list[Literal["verify", "complete", "extrapolate"]] = Field(
        default=[], description="Data work still needed; see app/power/todo.py"
    )
    missing: list[str] = Field(default=[], description="Empty fields: coordinates, address, town, size, published, power_figure")
    todo_note: str | None = Field(default=None, description="Why the site needs verifying")
    grid_zone: str | None = Field(default=None, description="Electricity Maps bidding zone, e.g. SE-SE3")
    carbon: "SiteCarbon | None" = Field(
        default=None, description="Grid carbon intensity for the zone; only with a commercial Electricity Maps plan"
    )


class SiteCarbon(BaseModel):
    zone_name: str
    source: str | None = None
    ci_class: str | None
    latest: float | None
    avg_24h: float | None
    avg_long_term: float | None
    is_estimated: bool | None
    stale: bool
    updated: datetime | None
    text_en: str
    text_sv: str


class SitePage(BaseModel):
    total: int
    items: list[SiteOut]


class ListingOut(BaseModel):
    source: str
    url: str
    first_seen: datetime
    last_seen: datetime
    published_on: date | None = None
    landlord: str | None = None
    summary: str | None = None
    note: str | None = None


class FindingOut(BaseModel):
    kind: str
    value: float | None
    unit: str | None
    value_kw: float | None
    expansion_mode: str | None
    sentence: str
    listing_url: str


class SiteDetail(SiteOut):
    listings: list[ListingOut]
    findings: list[FindingOut]


class SiteStats(BaseModel):
    sites: int
    by_category: dict[str, int]
    expansion_mentioned: int
    industrial_sites: int
    listings: int
    last_seen: datetime | None = Field(description="Most recent time a listing was seen: the data's 'as of'")
    stored_sites: int = Field(default=0, description="All sites stored, with or without a power signal")
    todo: dict[str, int] = Field(default={}, description="Sites per data task: verify, complete, extrapolate")


class ListingIn(BaseModel):
    url: str
    text: str
    source: str = "manual"
    source_id: str | None = None
    address: str | None = None
    city: str | None = None
    lat: float | None = None
    lon: float | None = None
    geo_precision: str | None = None
    property_types: list[str] = []
    size_min_m2: float | None = None
    size_max_m2: float | None = None
    deal_type: Literal["rent", "sale", "both", "unknown"] = "unknown"
    area_name: str | None = None
    published_on: date | None = None
    landlord: str | None = None
    summary: str | None = None
    note: str | None = None
    counts_as_available: bool | None = Field(
        default=None, description="Curator: the unit is vacant and its installed connection is usable today"
    )
    power_flags: list[str] = Field(default=[], description="Sheet flags, e.g. transformer, HV, datacenter")
    sheet_kw: float | None = Field(default=None, description="The team sheet's normalised connection, kW")
    sheet_stated: str | None = Field(default=None, description="That figure as stated, e.g. '1000 A'")
    text_is_excerpt: bool = Field(default=False, description="The text is a short excerpt: never replaces stored text")


class IngestResult(BaseModel):
    new: int
    updated: int
    unchanged: int
    site_ids: list[int]


class VerificationIn(BaseModel):
    verified_kw: float | None = Field(default=None, ge=0, description="Confirmed kW available today; null clears")
    note: str | None = None


SiteOut.model_rebuild()
SiteDetail.model_rebuild()
