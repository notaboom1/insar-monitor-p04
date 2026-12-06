from __future__ import annotations
import argparse
from datetime import datetime
import getpass
import json
import os
import sys
from pathlib import Path
from .acquire import acquire_epoch
from .catalogue import AsfCatalogue
from .config import load_settings
from .logging_setup import configure_logging
from .models import DiscoveryResult, Scene, SearchRequest
from .planning import build_burst_plan
from .provenance import verify_run
from .artifact_helpers import new_json as atomic_json, protect_output
from .replay import replay_run
from .subset import prepare_subset
from .download_config import load_download_settings
from .ingestion import preflight_burst, download_burst
from .multiburst import (prepare_multiburst_pair_request, prepare_multiburst_request,
                         prepare_multiburst_stack_request)
from .multiburst_runner import (assemble_multiburst_pair, assemble_multiburst_stack,
                                checkpoint_local_multiburst_pair)
from .controlled_pair import assemble_controlled_pair
from .safe_validation import extract_and_validate, validate_safe, validate_multiburst_safe, validate_multiburst_pair
from .safe_support import inspect_multiburst_pair_aoi_support
from .diagnostics import doctor, live_check
from .providers.cdse import CdseClient, CdseCredentials
from .orbits import fetch_precise_orbit


def _cdse_datetime(value: str | None):
    if value is None:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("CDSE dates must be ISO-8601, for example 2021-01-02T00:00:00Z") from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("CDSE dates must include a timezone")
    return parsed


def _cdse_credentials() -> CdseCredentials:
    credentials = CdseCredentials.from_environment()
    if credentials.mode != "MISSING":
        return credentials
    username = input("CDSE username: ").strip()
    password = getpass.getpass("CDSE password (hidden input): ")
    return CdseCredentials(username=username, password=password)


def main(argv=None) -> int | None:
    parser=argparse.ArgumentParser(description="Sentinel-1 metadata discovery, stack selection and subset planning. No simulated InSAR.")
    parser.add_argument("--config",type=Path,help="TOML settings; environment variables take precedence")
    sub=parser.add_subparsers(dest="command",required=True)
    search=sub.add_parser("search",help="Query real ASF metadata and select SLC candidate stacks")
    search.add_argument("request",type=Path)
    search.add_argument("--bursts",action="store_true")
    search.add_argument("--output",type=Path,required=True)
    for name,help_text in (("prepare-subset","Look up real bursts for selected SLC stacks; no data download"),
                           ("plan","Legacy burst-only layout plan; not a full SLC acquisition pipeline")):
        cmd=sub.add_parser(name,help=help_text)
        cmd.add_argument("discovery",type=Path)
        cmd.add_argument("--output",type=Path,required=True)
    replay=sub.add_parser("replay",help="Offline integrity-checked replay, never an automatic network fallback")
    replay.add_argument("run_dir",type=Path)
    replay.add_argument("--output",type=Path,required=True)
    verify=sub.add_parser("verify-run",help="Check hashes in recorded metadata evidence")
    verify.add_argument("run_dir",type=Path)
    acquire=sub.add_parser("acquire",help="Disabled legacy whole-epoch download; migrate to download-burst")
    acquire.add_argument("plan",type=Path)
    acquire.add_argument("--stack",type=int,required=True)
    acquire.add_argument("--epoch",type=int,required=True)
    acquire.add_argument("--output",type=Path,required=True)
    for name in ('preflight-burst', 'download-burst'):
        cmd=sub.add_parser(name,help='Inspect/download ONE explicitly selected burst as an official SAFE ZIP')
        cmd.add_argument('plan',type=Path)
        cmd.add_argument('--stack',type=int,default=0)
        cmd.add_argument('--epoch',type=int,default=0)
        cmd.add_argument('--burst',type=int,default=0)
        cmd.add_argument('--output',type=Path,required=True,help='Acquisition output directory')
    multiburst=sub.add_parser('prepare-multiburst',
        help='Prepare an explicit burst2safe request for one complete ASF epoch; does not download')
    multiburst.add_argument('plan',type=Path,help='Integrity-checked PREPARED_METADATA_ONLY subset JSON')
    multiburst.add_argument('--stack',type=int,default=0)
    multiburst.add_argument('--epoch',type=int,default=0)
    multiburst.add_argument('--output-dir',type=Path,required=True,
        help='Target directory to include in the generated command; not created')
    multiburst.add_argument('--executable',default='burst2safe',
        help='burst2safe executable name or absolute path')
    multiburst.add_argument('--output',type=Path,required=True,
        help='JSON request evidence; no credentials are included')
    multiburst_stack=sub.add_parser('prepare-multiburst-stack',
        help='Validate every complete acquisition in one ASF stack; metadata only, no data download')
    multiburst_stack.add_argument('plan',type=Path,help='Integrity-checked PREPARED_METADATA_ONLY subset JSON')
    multiburst_stack.add_argument('--stack',type=int,default=0)
    multiburst_stack.add_argument('--output-dir',type=Path,required=True,
        help='Proposed output directory; it is not created')
    multiburst_stack.add_argument('--output',type=Path,required=True,
        help='JSON review evidence; no credentials are included')
    assemble_stack=sub.add_parser('assemble-multiburst-stack',
        help='Assemble every selected ASF epoch through the pinned offline local2safe runtime')
    assemble_stack.add_argument('plan',type=Path,help='Integrity-checked PREPARED_METADATA_ONLY subset JSON')
    assemble_stack.add_argument('--stack',type=int,default=0)
    assemble_stack.add_argument('--output-dir',type=Path,required=True,
        help='New stack directory, or checkpointed directory when --resume is selected')
    assemble_stack.add_argument('--output',type=Path,required=True,help='New stack report JSON path')
    assemble_stack.add_argument('--confirm-download',action='store_true',
        help='Required before the bounded ASF transfer can start')
    assemble_stack.add_argument('--resume',action='store_true',help='Resume only from the matching stack checkpoint')
    assemble_stack.add_argument('--offline',action='store_true',help='Use verified asset cache only; never request data')
    assemble_stack.add_argument('--retry-partial',action='store_true',
        help='Preserve failed epoch files and assemble the retry in a new epoch directory')
    assemble_stack.add_argument('--keep-files',action='store_true',
        help='Copy each selected TIFF/XML asset into its epoch output for audit handoff')
    multiburst_pair=sub.add_parser('prepare-multiburst-pair',
        help='Validate reference/secondary bursts in one orbit stack; does not download')
    multiburst_pair.add_argument('plan',type=Path,help='Integrity-checked PREPARED_METADATA_ONLY subset JSON')
    multiburst_pair.add_argument('--stack',type=int,default=0)
    multiburst_pair.add_argument('--reference-epoch',type=int,required=True)
    multiburst_pair.add_argument('--secondary-epoch',type=int,required=True)
    multiburst_pair.add_argument('--output-dir',type=Path,required=True,
        help='Base directory for separate reference/secondary SAFE commands; not created')
    multiburst_pair.add_argument('--executable',default='burst2safe',
        help='burst2safe executable name or absolute path')
    multiburst_pair.add_argument('--output',type=Path,required=True,
        help='JSON pair-candidate evidence; no credentials are included')
    assemble_pair=sub.add_parser('assemble-multiburst-pair',
        help='Retrieve an explicitly confirmed prepared ASF pair through the bounded downloader and offline local2safe')
    assemble_pair.add_argument('plan',type=Path,help='Integrity-checked PREPARED_METADATA_ONLY subset JSON')
    assemble_pair.add_argument('--stack',type=int,default=0)
    assemble_pair.add_argument('--reference-epoch',type=int,required=True)
    assemble_pair.add_argument('--secondary-epoch',type=int,required=True)
    assemble_pair.add_argument('--output-dir',type=Path,required=True,
        help='New directory for both SAFEs, or checkpointed directory with --resume')
    assemble_pair.add_argument('--confirm-download',action='store_true',
        help='Required before the bounded ASF transfer can start')
    assemble_pair.add_argument('--keep-files',action='store_true',
        help='Preserve selected burst TIFF/XML inputs after SAFE assembly for offline audit')
    assemble_pair.add_argument('--resume',action='store_true',
        help='Reuse completed epochs only after SHA-256 and structural checks; partial epochs are refused')
    assemble_pair.add_argument('--offline',action='store_true',
        help='Require a complete local checkpoint; never invoke upstream or download')
    assemble_pair.add_argument('--retry-partial',action='store_true',
        help='With --resume, retry interrupted epochs in fresh directories while preserving failed attempts')
    checkpoint_pair = sub.add_parser('checkpoint-multiburst-pair',
        help='Register an existing local reference/secondary SAFE pair for offline reuse')
    checkpoint_pair.add_argument('plan',type=Path)
    checkpoint_pair.add_argument('--stack',type=int,default=0)
    checkpoint_pair.add_argument('--reference-epoch',type=int,required=True)
    checkpoint_pair.add_argument('--secondary-epoch',type=int,required=True)
    checkpoint_pair.add_argument('--output-dir',type=Path,required=True)
    checkpoint_pair.add_argument('--keep-files',action='store_true')
    controlled = sub.add_parser('assemble-controlled-pair',
        help='Metered project TIFF/XML transport followed by network-disabled upstream local2safe')
    controlled.add_argument('plan',type=Path)
    controlled.add_argument('--stack',type=int,default=0)
    controlled.add_argument('--reference-epoch',type=int,required=True)
    controlled.add_argument('--secondary-epoch',type=int,required=True)
    controlled.add_argument('--output-dir',type=Path,required=True)
    controlled.add_argument('--output',type=Path,required=True)
    controlled.add_argument('--sar-python',type=Path,required=True)
    controlled.add_argument('--offline',action='store_true')
    assemble_pair.add_argument('--output',type=Path,required=True,
        help='JSON acquisition and validation report; no credentials or raw logs are included')
    safe=sub.add_parser('validate-safe',help='Offline single-burst SAFE structural validation, no InSAR')
    safe.add_argument('safe_dir',type=Path)
    safe.add_argument('--output',type=Path,required=True)
    multi_safe=sub.add_parser('validate-multiburst-safe',
        help='Offline assembled multi-burst SAFE structural validation against a prepared epoch; no InSAR')
    multi_safe.add_argument('safe_dir',type=Path)
    multi_safe.add_argument('plan',type=Path,help='Integrity-checked PREPARED_METADATA_ONLY subset JSON')
    multi_safe.add_argument('--stack',type=int,default=0)
    multi_safe.add_argument('--epoch',type=int,default=0)
    multi_safe.add_argument('--output',type=Path,required=True)
    multi_pair=sub.add_parser('validate-multiburst-pair',
        help='Offline structural validation for both assembled SAFEs in a prepared pair; no InSAR')
    multi_pair.add_argument('reference_safe',type=Path)
    multi_pair.add_argument('secondary_safe',type=Path)
    multi_pair.add_argument('plan',type=Path,help='Integrity-checked PREPARED_METADATA_ONLY subset JSON')
    multi_pair.add_argument('--stack',type=int,default=0)
    multi_pair.add_argument('--reference-epoch',type=int,required=True)
    multi_pair.add_argument('--secondary-epoch',type=int,required=True)
    multi_pair.add_argument('--output',type=Path,required=True)
    support=sub.add_parser('inspect-multiburst-aoi-support',
        help='Offline sampled AOI support estimate for a structurally validated pair; no scientific gate')
    support.add_argument('reference_safe',type=Path)
    support.add_argument('secondary_safe',type=Path)
    support.add_argument('plan',type=Path,help='Integrity-checked prepared subset; uses query.aoi')
    support.add_argument('--stack',type=int,default=0)
    support.add_argument('--reference-epoch',type=int,required=True)
    support.add_argument('--secondary-epoch',type=int,required=True)
    support.add_argument('--spacing-m',type=float,default=20,help='AOI sampling spacing in metres')
    support.add_argument('--output',type=Path,required=True)
    equal=sub.add_parser('compare-safe-snap-samples',help='Exact offline SAFE TIFF vs declared SNAP split/orbit int16 I/Q')
    equal.add_argument('tiff',type=Path)
    equal.add_argument('i_band',type=Path)
    equal.add_argument('q_band',type=Path)
    equal.add_argument('--target-stage',choices=['split','orbit'],default='split',
                       help='Declared target stage; equality does not validate processing provenance')
    equal.add_argument('--output',type=Path,required=True)
    parent_equal=sub.add_parser('compare-parent-slc-samples',
        help='Exact offline TIFF comparison; parent identity is caller-declared and not verified')
    parent_equal.add_argument('assembled_tiff',type=Path)
    parent_equal.add_argument('parent_slc_tiff',type=Path)
    parent_equal.add_argument('--output',type=Path,required=True)
    burst_equal=sub.add_parser('compare-burst-source-samples',
        help='Exact offline equality between ordered burst TIFFs and an assembled SAFE TIFF')
    burst_equal.add_argument('assembled_tiff',type=Path)
    burst_equal.add_argument('burst_tiffs',type=Path,nargs='+')
    burst_equal.add_argument('--output',type=Path,required=True)
    esd=sub.add_parser('inspect-snap-esd',help='Offline SNAP DIMAP ESD estimates; no scientific acceptance gate')
    esd.add_argument('dimap',type=Path)
    esd.add_argument('--output',type=Path,required=True)
    raster=sub.add_parser('inspect-raster-aoi-support',help='Offline declared-grid binary signal support; no scientific acceptance')
    raster.add_argument('signal_band',type=Path,help='Unscaled single-band ENVI 0/1 complex-signal flags')
    raster.add_argument('grid',type=Path,help='JSON with aoi, crs and six GDAL geotransform coefficients')
    raster.add_argument('--phase-band',type=Path,help='Optional aligned ENVI phase band; numeric zero is preserved')
    raster.add_argument('--require-georeferencing',action='store_true',help='Require matching north-up WGS84 UTM ENVI header grids')
    raster.add_argument('--signal-nodata',type=float,help='Explicit signal NoData sentinel (including nan); 0/1 forbidden')
    raster.add_argument('--phase-nodata',type=float,help='Explicit phase NoData; must agree with ENVI header if present')
    raster.add_argument('--output',type=Path,required=True)
    raster_verify=sub.add_parser('verify-raster-report',help='Rehash raster-report inputs inside explicitly supplied local roots')
    raster_verify.add_argument('report',type=Path)
    raster_verify.add_argument('--input-root',type=Path,action='append',required=True)
    raster_verify.add_argument('--output',type=Path,required=True)
    burst_archive=sub.add_parser('validate-burst-archive',help='Safely extract and validate one downloaded burst SAFE against catalogue metadata')
    burst_archive.add_argument('archive',type=Path)
    burst_archive.add_argument('expected_scene',type=Path,help='JSON file containing the selected burst Scene metadata')
    burst_archive.add_argument('--output',type=Path,required=True,help='New output directory; existing paths are never overwritten')
    doc=sub.add_parser('doctor',help='Check local dependencies, DNS and credential presence; no secrets or SLC download')
    doc.add_argument('--output',type=Path,required=True)
    live=sub.add_parser('live-check',help='Real SLC -> bursts -> replay, optionally ONE authenticated SAFE; failures are nonzero')
    live.add_argument('request',type=Path)
    live.add_argument('--output',type=Path,required=True,help='New directory for live evidence')
    live.add_argument('--download-one-burst',action='store_true')
    orbit=sub.add_parser('fetch-poeorb',help='Fetch one exact, verified ESA Sentinel-1 precise orbit for a local acquisition')
    orbit.add_argument('--platform',choices=['S1A','S1B','S1C','S1D'],required=True)
    orbit.add_argument('--start-utc',required=True,help='Acquisition start in ISO-8601 with UTC offset')
    orbit.add_argument('--stop-utc',required=True,help='Acquisition stop in ISO-8601 with UTC offset')
    orbit.add_argument('--output-dir',type=Path,required=True,help='Cache/output directory for the verified .EOF and source ZIP')
    orbit.add_argument('--output',type=Path,required=True,help='New JSON provenance receipt path')
    orbit.add_argument('--confirm',action='store_true',required=True,
                       help='Required to allow bounded requests to the official ESA POEORB catalogue')
    cdse_search = sub.add_parser('cdse-search', help='Search the public CDSE Sentinel-1 burst catalogue')
    cdse_search.add_argument('--parent-product-name')
    cdse_search.add_argument('--start')
    cdse_search.add_argument('--end')
    cdse_search.add_argument('--polarization', default='VV')
    cdse_search.add_argument('--swath', default='IW2')
    cdse_search.add_argument('--orbit-direction', choices=['ASCENDING', 'DESCENDING'])
    cdse_search.add_argument('--platform')
    cdse_search.add_argument('--relative-orbit', type=int)
    cdse_search.add_argument('--burst-id', type=int)
    cdse_search.add_argument('--absolute-burst-id', type=int)
    cdse_search.add_argument('--aoi-json', type=Path,
                             help='Polygon/MultiPolygon GeoJSON, or a project request JSON containing an aoi field')
    cdse_search.add_argument('--top', type=int, default=100)
    cdse_search.add_argument('--output', type=Path, required=True)
    cdse_download = sub.add_parser('cdse-download-burst', help='Download one CDSE burst ZIP by catalogue UUID')
    cdse_download.add_argument('burst_id', help='CDSE catalogue UUID, not ASF fullBurstID')
    cdse_download.add_argument('--output', type=Path, required=True, help='Output ZIP file')
    cdse_pair = sub.add_parser('cdse-download-orbit-pair',
                               help='Download one explicitly selected ASCENDING and DESCENDING burst pair')
    cdse_pair.add_argument('ascending_id', help='CDSE UUID with OrbitDirection=ASCENDING')
    cdse_pair.add_argument('descending_id', help='CDSE UUID with OrbitDirection=DESCENDING')
    cdse_pair.add_argument('--output-dir', type=Path, required=True, help='New or existing output directory')
    isce_stack = sub.add_parser('isce2-stack',
        help='Run ISCE2 topsStack from a verified preparation manifest (native Linux runtime required)')
    isce_stack.add_argument('manifest', type=Path, help='P1.2 INPUTS_VERIFIED preparation manifest JSON')
    isce_stack.add_argument('--slc-dir', type=Path, required=True, help='Directory with one assembled SAFE per acquisition')
    isce_stack.add_argument('--orbit-dir', type=Path, required=True, help='Directory with verified precise orbit files')
    isce_stack.add_argument('--aux-dir', type=Path, required=True, help='ISCE2 Sentinel-1 auxiliary directory')
    isce_stack.add_argument('--dem', type=Path, required=True, help='ISCE2-format DEM with XML sidecar and ellipsoidal heights')
    isce_stack.add_argument('--work-dir', type=Path, required=True, help='Dedicated empty directory for this processing run')
    isce_stack.add_argument('--bbox', type=float, nargs=4, required=True, metavar=('SOUTH','NORTH','WEST','EAST'))
    isce_stack.add_argument('--workflow', choices=('slc','interferogram'), default='slc')
    isce_stack.add_argument('--coregistration', choices=('NESD','geometry'), default='NESD')
    isce_stack.add_argument('--connections', type=int, default=1)
    isce_stack.add_argument('--executable', default='stackSentinel.py')
    isce_stack.add_argument('--runner', default='bash')
    isce_stack.add_argument('--timeout-seconds', type=float, default=86400)
    isce_stack.add_argument('--launch-receipt', type=Path, required=True,
                            help='Create-only, short-lived input/configuration/engine receipt')
    isce_stack.add_argument('--prepare-only', action='store_true',
                            help='Prepare the launch receipt and exit without running ISCE2')
    sbas_network = sub.add_parser('prepare-sbas-network', help='Validate measured SBAS baselines against completed ISCE2 IFGs')
    sbas_network.add_argument('stack_dir', type=Path)
    sbas_network.add_argument('acquisitions', type=Path, help='JSON array: acquisition_id and timezone-aware date')
    sbas_network.add_argument('baselines', type=Path, help='JSON array: date1, date2, perpendicular_m')
    sbas_network.add_argument('--output', type=Path, required=True)
    sbas_network.add_argument('--max-temporal-days', type=float, default=48)
    sbas_network.add_argument('--max-perpendicular-m', type=float, default=150)
    sbas_network.add_argument('--coregistration', choices=('NESD','geometry'), default='NESD')
    mintpy_run = sub.add_parser('run-mintpy-sbas', help='Run MintPy on a validated ISCE2 SBAS stack (native Linux runtime required)')
    mintpy_run.add_argument('stack_dir', type=Path)
    mintpy_run.add_argument('network_report', type=Path)
    mintpy_run.add_argument('--template', type=Path, required=True)
    mintpy_run.add_argument('--reference-lalo', type=float, nargs=2, required=True, metavar=('LAT','LON'))
    mintpy_run.add_argument('--swath', choices=('IW1','IW2','IW3'), default='IW2')
    mintpy_run.add_argument('--work-dir', type=Path, required=True)
    mintpy_run.add_argument('--executable', default='smallbaselineApp.py')
    mintpy_run.add_argument('--timeout-seconds', type=float, default=86400)
    mintpy_run.add_argument('--launch-receipt', type=Path, required=True,
                            help='Create-only, short-lived input/template/engine receipt')
    mintpy_run.add_argument('--engine-build-digest', required=True,
                            help='SHA-256 of the pinned MintPy runtime image/build; must match INSAR_ENGINE_BUILD_DIGEST')
    mintpy_run.add_argument('--prepare-only', action='store_true',
                            help='Create the MintPy template and launch receipt; do not run processing')
    native_run = sub.add_parser('run-native-sbas', help='Invert prepared unwrapped IFGs with the Native SBAS engine')
    native_run.add_argument('stack', type=Path)
    native_run.add_argument('--input-format', choices=('native', 'mintpy'), default='native')
    native_run.add_argument('--parameters', type=Path, required=True)
    native_run.add_argument('--output-dir', type=Path, required=True)
    native_job = sub.add_parser('run-native-job', help='Run one local native-job/1 specification; no SLC downloads')
    native_job.add_argument('specification', type=Path, help='Local insar-native-job/1 JSON')
    native_job.add_argument('--output-dir', type=Path, required=True)
    native_job.add_argument('--resume', action='store_true', help='Resume only a matching retained native output')
    native_job.add_argument('--confirm-auxiliary-downloads', action='store_true',
        help='Required if the SAFE specification opts into bounded official ESA POEORB retrieval')
    native_verify = sub.add_parser('verify-native-sbas', help='Verify a completed Native SBAS product and its integrity receipt')
    native_verify.add_argument('run_dir', type=Path)
    for command, help_text in (
            ('export-native-sbas-csv', 'Export Native SBAS trajectories with units and quality fields'),
            ('export-native-sbas-mintpy', 'Export UTC_DATE results in the documented MintPy HDF5 data profile')):
        native_export = sub.add_parser(command, help=help_text)
        native_export.add_argument('run_dir', type=Path)
        native_export.add_argument('--include-reference', action='store_true')
        native_export.add_argument('--output' if command.endswith('csv') else '--output-dir',
                                   type=Path, required=True)
    quality_run = sub.add_parser('validate-science', help='Offline independent relative LOS comparison with verified evidence and explicit acceptance policy')
    quality_run.add_argument('manifest', type=Path)
    quality_run.add_argument('--output', type=Path, required=True)
    comparison_run = sub.add_parser('compare-products',
        help='Run an explicit V2 PS/SBAS/GNSS comparison request and persist its immutable report')
    comparison_run.add_argument('request', type=Path, help='insar-comparison-request/1 JSON with candidate/reference, policy and plan')
    comparison_run.add_argument('--reports-dir', type=Path, required=True,
        help='Directory for content-addressed PASS/FAIL/BLOCKED reports')
    science_admission = sub.add_parser('assess-science-readiness',
        help='Assess one frozen scoped evaluator receipt against current MintPy/quality evidence; never processes SAR')
    science_admission.add_argument('scope', type=Path, help='Frozen scope JSON used for HDF5 validation')
    science_admission.add_argument('work_dir', type=Path, help='MintPy output directory with execution record/products')
    science_admission.add_argument('ledger', type=Path, help='Evidence ledger with source and independent holdout hashes')
    science_admission.add_argument('evaluation', type=Path, help='Scoped independent evaluator receipt JSON')
    science_admission.add_argument('--launch-receipt', type=Path, required=True)
    science_admission.add_argument('--output', type=Path, required=True)
    args=parser.parse_args(argv)
    try:
        # Construct the explicit CLI read/write set before network or processing.
        inputs = []
        for name, value in vars(args).items():
            if name in {'output', 'output_dir', 'reports_dir', 'template', 'work_dir', 'sar_python', 'input_root'}:
                continue
            if name == 'launch_receipt' and getattr(args, 'prepare_only', False):
                continue
            for item in value if isinstance(value, list) else [value]:
                if isinstance(item, Path):
                    inputs.append(item)
                    if item.suffix.lower() == '.img':
                        inputs.append(item.with_suffix('.hdr'))
                    if item.suffix.lower() == '.dim':
                        inputs.append(item.with_suffix('.data'))
                    inputs.extend(p for p in item.resolve().parents if p.name.upper().endswith('.SAFE'))
        source_root = Path(__file__).resolve().parents[2]
        inputs.extend(source_root / name for name in ('src', 'scripts', 'tests'))
        if args.command == 'assess-science-readiness':
            inputs.extend([args.scope, args.work_dir, args.ledger, args.evaluation, args.launch_receipt])
        directory_commands = {'preflight-burst', 'download-burst', 'validate-burst-archive', 'live-check', 'acquire'}
        if hasattr(args, 'output'):
            protect_output(args.output, inputs, new_file=args.command not in directory_commands)
        if hasattr(args, 'output_dir'):
            protect_output(args.output_dir, inputs, new_file=False)
        if args.command == 'fetch-poeorb':
            protect_output(args.output, [args.output_dir], new_file=True)
            protect_output(args.output_dir, [args.output], new_file=False)
        if hasattr(args, 'reports_dir'):
            protect_output(args.reports_dir, inputs, new_file=False)
        if args.command == 'run-mintpy-sbas':
            protect_output(args.work_dir, inputs, new_file=False)
            if args.prepare_only:
                protect_output(args.template, inputs, new_file=True)
                protect_output(args.launch_receipt, inputs, new_file=True)
            else:
                inputs.extend([args.template, args.launch_receipt])
        elif args.command == 'isce2-stack':
            protect_output(args.work_dir, inputs, new_file=False)
            if args.prepare_only:
                protect_output(args.launch_receipt, inputs, new_file=True)
            else:
                inputs.append(args.launch_receipt)
        elif args.command == 'prepare-sbas-network':
            protect_output(args.output, inputs, new_file=True)
        settings=load_settings(args.config)
        configure_logging(settings.log_level)
        if args.command == 'compare-products':
            from .comparison import run_comparison_request
            result = run_comparison_request(args.request, args.reports_dir)
            report = result['report']
            summary = {'report_path': result['path'], 'report_sha256': report['report_sha256'],
                'decision': report['decision'], 'scientific_readiness': report['scientific_readiness'],
                'scientific_acceptance': report['scientific_acceptance']}
            print(json.dumps(summary, indent=2, ensure_ascii=False, allow_nan=False))
            exit_codes = {'NUMERICAL_PASS': 0, 'PASS': 0, 'NUMERICAL_FAIL': 2, 'FAIL': 2,
                'INCONCLUSIVE': 3, 'BLOCKED': 4}
            exit_code = exit_codes.get(report['decision'], 4)
            if exit_code:
                parser.exit(exit_code, f"Comparison decision {report['decision']}; inspect the persisted report.\n")
            return 0
        if args.command == 'run-native-sbas':
            from .processing.native_sbas_workflow import load_native_sbas_config, run_native_sbas
            result = run_native_sbas(args.stack, args.output_dir,
                config=load_native_sbas_config(args.parameters), input_format=args.input_format)
            print(json.dumps(result, indent=2, ensure_ascii=True, allow_nan=False))
            return
        if args.command == 'run-native-job':
            from .processing.native_pipeline import run_native_job
            specification = json.loads(args.specification.read_text(encoding='utf-8'))
            automatic_inputs = None
            if isinstance(specification, dict) and specification.get('auto_fetch_precise_orbits') is True:
                if not args.confirm_auxiliary_downloads:
                    parser.error('--confirm-auxiliary-downloads is required by auto_fetch_precise_orbits=true')
                auxiliary = args.output_dir.absolute().parent / (args.output_dir.name + '.auxiliary')
                protect_output(auxiliary, inputs, new_file=False)
                from .automatic_inputs import prepare_native_job_inputs
                specification, automatic_inputs = prepare_native_job_inputs(specification, auxiliary,
                    confirmed=True, progress=lambda event: print(json.dumps(event, ensure_ascii=False), file=sys.stderr, flush=True))
            result = run_native_job(specification, args.output_dir, resume=args.resume)
            print(json.dumps({"result": result,
                "automatic_inputs": ({"manifest_sha256": automatic_inputs["manifest_sha256"],
                    "entry_count": automatic_inputs["entry_count"],
                    "acquisition_ids": automatic_inputs["acquisition_ids"]} if automatic_inputs else None)},
                indent=2, ensure_ascii=True, allow_nan=False))
            return 0
        elif args.command == 'verify-native-sbas':
            from .processing.native_sbas_workflow import verify_native_sbas_output
            print(json.dumps(verify_native_sbas_output(args.run_dir), indent=2, ensure_ascii=True, allow_nan=False))
            return
        elif args.command == 'export-native-sbas-csv':
            from .processing.native_sbas_export import export_native_sbas_csv
            result = export_native_sbas_csv(args.run_dir, args.output, include_reference=args.include_reference)
            print(json.dumps(result, indent=2, ensure_ascii=True, allow_nan=False))
            return
        elif args.command == 'export-native-sbas-mintpy':
            from .processing.native_sbas_export import export_native_sbas_mintpy
            result = export_native_sbas_mintpy(args.run_dir, args.output_dir, include_reference=args.include_reference)
            print(json.dumps(result, indent=2, ensure_ascii=True, allow_nan=False))
            return
        if args.command == 'validate-science':
            from .quality import load_and_assess_quality, quality_manifest_input_paths
            result = load_and_assess_quality(args.manifest)
            declared_inputs = quality_manifest_input_paths(
                args.manifest, expected_sha256=result.get('manifest_sha256'))
            protect_output(args.output, declared_inputs, new_file=True)
            atomic_json(args.output, result)
            print(str(args.output))
            if result['scientific_decision'] != 'PASS':
                parser.exit(2, f"Scientific comparison {result['scientific_decision']}; inspect the scoped report.\n")
            return
        elif args.command == 'isce2-stack':
            from .processing.isce2 import execute_stack, prepare_stack_launch
            manifest = json.loads(args.manifest.read_text(encoding='utf-8'))
            if args.prepare_only:
                result = prepare_stack_launch(manifest, manifest_path=args.manifest,
                    launch_receipt=args.launch_receipt, slc_directory=args.slc_dir,
                    orbit_directory=args.orbit_dir, aux_directory=args.aux_dir,
                    dem_file=args.dem, work_directory=args.work_dir, bbox=args.bbox,
                    workflow=args.workflow, coregistration=args.coregistration,
                    connections=args.connections, executable=args.executable,
                    runner=args.runner)
                print(json.dumps(result, indent=2, ensure_ascii=False))
                return
            result = execute_stack(manifest, slc_directory=args.slc_dir,
                orbit_directory=args.orbit_dir, aux_directory=args.aux_dir, dem_file=args.dem,
                work_directory=args.work_dir, bbox=args.bbox, workflow=args.workflow,
                coregistration=args.coregistration, connections=args.connections,
                executable=args.executable, runner=args.runner, timeout_seconds=args.timeout_seconds,
                launch_receipt=args.launch_receipt, manifest_path=args.manifest)
            print(json.dumps(result, indent=2, ensure_ascii=False))
            return
        elif args.command == 'prepare-sbas-network':
            from .processing.sbas import prepare_sbas_network
            result = prepare_sbas_network(args.stack_dir,
                json.loads(args.acquisitions.read_text(encoding='utf-8')),
                json.loads(args.baselines.read_text(encoding='utf-8')),
                max_temporal_days=args.max_temporal_days,
                max_perpendicular_m=args.max_perpendicular_m,
                coregistration=args.coregistration)
            args.output.parent.mkdir(parents=True, exist_ok=True)
            with args.output.open('x', encoding='utf-8') as stream:
                json.dump(result, stream, indent=2, ensure_ascii=False)
                stream.write('\n')
            print(json.dumps(result, indent=2, ensure_ascii=False))
            return
        elif args.command == 'run-mintpy-sbas':
            from .processing.mintpy import execute_mintpy, prepare_mintpy_launch
            template_path = args.template.resolve()
            work_path = args.work_dir.resolve()
            if template_path == work_path or template_path in work_path.parents or work_path in template_path.parents:
                raise ValueError('MintPy template and work directory must be separate paths')
            if work_path.exists() and any(work_path.iterdir()):
                raise ValueError('MintPy work directory must be empty; existing artifacts are never overwritten')
            network = json.loads(args.network_report.read_text(encoding='utf-8'))
            if args.prepare_only:
                result = prepare_mintpy_launch(args.stack_dir, network,
                    network_report_path=args.network_report, template_path=args.template,
                    launch_receipt=args.launch_receipt, work_directory=args.work_dir,
                    reference_lalo=args.reference_lalo, swath=args.swath,
                    executable=args.executable, engine_build_digest=args.engine_build_digest)
            else:
                result = execute_mintpy(args.template, args.work_dir,
                    stack_root=args.stack_dir, network_report=network,
                    network_report_path=args.network_report,
                    reference_lalo=args.reference_lalo, swath=args.swath,
                    executable=args.executable, timeout_seconds=args.timeout_seconds,
                    launch_receipt=args.launch_receipt,
                    engine_build_digest=args.engine_build_digest)
            print(json.dumps(result, indent=2, ensure_ascii=False))
            return
        elif args.command == 'assess-science-readiness':
            from .processing.hdf5_validation import validate_mintpy_hdf5_products
            from .quality_admission import assess_scoped_science_admission
            scope = json.loads(args.scope.read_text(encoding='utf-8')) if args.scope.is_file() else None
            ledger = json.loads(args.ledger.read_text(encoding='utf-8')) if args.ledger.is_file() else None
            evaluation = json.loads(args.evaluation.read_text(encoding='utf-8')) if args.evaluation.is_file() else None
            record_path = args.work_dir / 'mintpy-execution-record.json'
            execution = json.loads(record_path.read_text(encoding='utf-8')) if record_path.is_file() else None
            hdf5_report = validate_mintpy_hdf5_products(
                args.work_dir, scope if isinstance(scope, dict) else {},
                launch_receipt_path=args.launch_receipt)
            result = assess_scoped_science_admission(
                expected_scope=scope if isinstance(scope, dict) else None,
                expected_scope_path=args.scope,
                execution_record=execution if isinstance(execution, dict) else None,
                execution_record_path=record_path,
                hdf5_report=hdf5_report,
                quality_ledger=ledger if isinstance(ledger, dict) else None,
                evidence_root=args.ledger.parent,
                evaluator_report=evaluation if isinstance(evaluation, dict) else None,
                evaluator_report_path=args.evaluation)
            atomic_json(args.output, result)
            print(json.dumps(result, indent=2, ensure_ascii=False))
            return
        elif args.command=="search":
            q=SearchRequest.model_validate_json(args.request.read_text(encoding="utf-8"))
            result=AsfCatalogue(settings=settings).search(q,bursts=args.bursts).model_dump(mode="json")
        elif args.command in {"plan","prepare-subset"}:
            d=DiscoveryResult.model_validate_json(args.discovery.read_text(encoding="utf-8"))
            result=build_burst_plan(d) if args.command=="plan" else prepare_subset(d,AsfCatalogue(settings=settings))
        elif args.command=="replay": result=replay_run(args.run_dir)
        elif args.command=="verify-run":
            print(json.dumps(verify_run(args.run_dir),indent=2,ensure_ascii=False));return
        elif args.command in {'preflight-burst','download-burst'}:
            cfg=load_download_settings(args.config)
            plan=json.loads(args.plan.read_text(encoding='utf-8'))
            fn=preflight_burst if args.command=='preflight-burst' else download_burst
            result=fn(plan,args.stack,args.epoch,args.burst,args.output,cfg)
            print(json.dumps(result,indent=2,ensure_ascii=False));return
        elif args.command=='prepare-multiburst':
            plan=json.loads(args.plan.read_text(encoding='utf-8'))
            result=prepare_multiburst_request(plan,args.stack,args.epoch,args.output_dir,
                                              executable=args.executable).model_dump()
        elif args.command=='prepare-multiburst-stack':
            plan=json.loads(args.plan.read_text(encoding='utf-8'))
            result=prepare_multiburst_stack_request(plan,args.stack,args.output_dir).model_dump()
        elif args.command=='assemble-multiburst-stack':
            plan=json.loads(args.plan.read_text(encoding='utf-8'))
            result=assemble_multiburst_stack(
                plan,args.stack,args.output_dir,args.output,confirm_download=args.confirm_download,
                resume=args.resume,offline=args.offline,retry_partial=args.retry_partial,
                keep_files=args.keep_files,
                settings=load_download_settings(args.config))
            print(json.dumps(result,indent=2,ensure_ascii=False))
            return
        elif args.command=='prepare-multiburst-pair':
            plan=json.loads(args.plan.read_text(encoding='utf-8'))
            result=prepare_multiburst_pair_request(
                plan,args.stack,args.reference_epoch,args.secondary_epoch,args.output_dir,
                executable=args.executable).model_dump()
        elif args.command=='assemble-multiburst-pair':
            plan=json.loads(args.plan.read_text(encoding='utf-8'))
            result=assemble_multiburst_pair(
                plan,args.stack,args.reference_epoch,args.secondary_epoch,args.output_dir,args.output,
                keep_files=args.keep_files,confirm_download=args.confirm_download,
                resume=args.resume,offline=args.offline,retry_partial=args.retry_partial,
                settings=load_download_settings(args.config))
            print(json.dumps(result,indent=2,ensure_ascii=False))
            return
        elif args.command=='checkpoint-multiburst-pair':
            plan=json.loads(args.plan.read_text(encoding='utf-8'))
            result=checkpoint_local_multiburst_pair(plan,args.stack,args.reference_epoch,
                args.secondary_epoch,args.output_dir,keep_files=args.keep_files,
                settings=load_download_settings(args.config))
            print(json.dumps(result,indent=2,ensure_ascii=False))
            return
        elif args.command=='assemble-controlled-pair':
            plan=json.loads(args.plan.read_text(encoding='utf-8'))
            result=assemble_controlled_pair(plan,args.stack,args.reference_epoch,args.secondary_epoch,
                args.output_dir,args.output,sar_python=args.sar_python,
                settings=load_download_settings(args.config),offline=args.offline)
            print(json.dumps(result,indent=2,ensure_ascii=False))
            return
        elif args.command=='validate-safe':
            result=validate_safe(args.safe_dir,settings=load_download_settings(args.config))
        elif args.command=='validate-multiburst-safe':
            plan=json.loads(args.plan.read_text(encoding='utf-8'))
            request=prepare_multiburst_request(plan,args.stack,args.epoch,'.')
            wanted=set(request.granule_ids)
            scenes=[Scene.model_validate(item) for item in plan['burst_products'] if item.get('granule_id') in wanted]
            by_id={scene.granule_id:scene for scene in scenes}
            ordered=[by_id[granule_id] for granule_id in request.granule_ids]
            result=validate_multiburst_safe(args.safe_dir,ordered,settings=load_download_settings(args.config))
        elif args.command in {'validate-multiburst-pair','inspect-multiburst-aoi-support'}:
            plan=json.loads(args.plan.read_text(encoding='utf-8'))
            request=prepare_multiburst_pair_request(
                plan,args.stack,args.reference_epoch,args.secondary_epoch,'.')
            product_by_id={item.get('granule_id'):Scene.model_validate(item) for item in plan['burst_products']}
            reference=[product_by_id[granule_id] for granule_id in request.reference.granule_ids]
            secondary=[product_by_id[granule_id] for granule_id in request.secondary.granule_ids]
            if args.command=='inspect-multiburst-aoi-support':
                result=inspect_multiburst_pair_aoi_support(
                    args.reference_safe,args.secondary_safe,reference,secondary,
                    plan.get('query',{}).get('aoi'),spacing_m=args.spacing_m,
                    settings=load_download_settings(args.config))
            else:
                result=validate_multiburst_pair(
                    args.reference_safe,args.secondary_safe,reference,secondary,
                    settings=load_download_settings(args.config))
        elif args.command=='validate-burst-archive':
            expected=Scene.model_validate_json(args.expected_scene.read_text(encoding='utf-8'))
            result=extract_and_validate(args.archive,args.output,expected,load_download_settings(args.config))
            print(json.dumps(result,indent=2,ensure_ascii=False))
            return
        elif args.command=='compare-safe-snap-samples':
            from .sample_equality import compare_safe_snap_split_samples
            result=compare_safe_snap_split_samples(args.tiff,args.i_band,args.q_band,target_stage=args.target_stage)
            atomic_json(args.output,result)
            print(str(args.output))
            if result['mismatching_complex_samples']:
                parser.exit(1,'SAFE/SNAP sample mismatch; inspect the retained comparison report.\n')
            return
        elif args.command=='compare-parent-slc-samples':
            from .sample_equality import compare_parent_slc_samples
            result=compare_parent_slc_samples(args.assembled_tiff,args.parent_slc_tiff)
            atomic_json(args.output,result)
            print(str(args.output))
            if result['mismatching_complex_samples']:
                parser.exit(1,'Parent-SLC sample mismatch; inspect the retained comparison report.\n')
            return
        elif args.command=='compare-burst-source-samples':
            from .sample_equality import compare_assembled_to_burst_sources
            result=compare_assembled_to_burst_sources(args.assembled_tiff,args.burst_tiffs)
            atomic_json(args.output,result)
            print(str(args.output))
            if result['mismatching_complex_samples']:
                parser.exit(1,'Burst-source sample mismatch; inspect the retained comparison report.\n')
            return
        elif args.command=='inspect-snap-esd':
            from .snap_diagnostics import inspect_snap_esd
            result=inspect_snap_esd(args.dimap)
        elif args.command=='inspect-raster-aoi-support':
            from .raster_diagnostics import inspect_raster_aoi_support
            result=inspect_raster_aoi_support(args.signal_band,args.grid,phase_band=args.phase_band,
                                            require_georeferencing=args.require_georeferencing,
                                            signal_nodata=args.signal_nodata,phase_nodata=args.phase_nodata)
        elif args.command=='verify-raster-report':
            from .raster_diagnostics import verify_raster_report
            result=verify_raster_report(args.report,args.input_root)
            protected=[args.report.resolve(),*[Path(item['path']).resolve() for item in result['input_checks']]]
            if args.output.resolve() in protected:
                raise ValueError('Verification output must not overwrite its report or evidence inputs')
            atomic_json(args.output,result)
            print(str(args.output))
            if result['failed_input_checks']:
                parser.exit(1,'Raster report inputs changed or are missing; inspect the verification report.\n')
            return
        elif args.command=='doctor': result=doctor()
        elif args.command=='live-check':
            report=live_check(args.request,args.output,settings,get_one_burst=args.download_one_burst,
                              download_settings=load_download_settings(args.config))
            print(str(args.output/'validation.json'))
            if report['status']!='PASSED':
                parser.exit(1,'Live validation failed; inspect validation.json and catalogue_runs. No fallback data.\n')
            return
        elif args.command == 'fetch-poeorb':
            result = fetch_precise_orbit(args.platform, args.start_utc, args.stop_utc,
                args.output_dir, confirmed=args.confirm,
                progress=lambda event: print(json.dumps(event, ensure_ascii=False), file=sys.stderr))
            atomic_json(args.output, result)
            print(str(args.output))
            return 0
        elif args.command == 'cdse-search':
            aoi_document = None
            if args.aoi_json:
                aoi_document = json.loads(args.aoi_json.read_text(encoding='utf-8'))
                if isinstance(aoi_document, dict) and 'aoi' in aoi_document:
                    aoi_document = aoi_document['aoi']
            with CdseClient(settings=load_download_settings(args.config)) as provider:
                result = [item.model_dump() for item in provider.search_bursts(
                    parent_product_name=args.parent_product_name,
                    start=_cdse_datetime(args.start), end=_cdse_datetime(args.end),
                    polarization=args.polarization, swath=args.swath,
                    orbit_direction=args.orbit_direction, platform=args.platform,
                    relative_orbit=args.relative_orbit, burst_id=args.burst_id,
                    absolute_burst_id=args.absolute_burst_id, aoi=aoi_document, top=args.top,
                )]
            atomic_json(args.output, {'provider': 'CDSE', 'bursts': result})
            print(str(args.output))
            return
        elif args.command == 'cdse-download-burst':
            with CdseClient(credentials=_cdse_credentials(), settings=load_download_settings(args.config)) as provider:
                result = provider.download_burst(args.burst_id, args.output)
            print(json.dumps(result, indent=2, ensure_ascii=False))
            return
        elif args.command == 'cdse-download-orbit-pair':
            with CdseClient(credentials=_cdse_credentials(), settings=load_download_settings(args.config)) as provider:
                result = provider.download_orbit_pair(args.ascending_id, args.descending_id, args.output_dir)
            print(json.dumps(result, indent=2, ensure_ascii=False))
            if result['status'] != 'CDSE_ORBIT_PAIR_RECEIVED':
                parser.exit(1, 'CDSE orbit pair is incomplete; keep successful archives and retry failed UUIDs individually.\n')
            return
        else:
            result=acquire_epoch(json.loads(args.plan.read_text(encoding="utf-8")),args.stack,args.epoch,args.output)
            print(json.dumps(result,indent=2));return
        atomic_json(args.output,result)
        print(str(args.output))
    except (ValueError,RuntimeError,OSError) as exc:
        parser.exit(1,f"ERROR: {exc}\n")

if __name__=="__main__": main()
