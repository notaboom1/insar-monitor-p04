from __future__ import annotations
import argparse
from datetime import datetime
import getpass
import json
import os
from pathlib import Path
from .acquire import acquire_epoch
from .catalogue import AsfCatalogue
from .config import load_settings
from .logging_setup import configure_logging
from .models import DiscoveryResult, Scene, SearchRequest
from .planning import build_burst_plan
from .provenance import atomic_json, verify_run
from .replay import replay_run
from .subset import prepare_subset
from .download_config import load_download_settings
from .ingestion import preflight_burst, download_burst
from .multiburst import prepare_multiburst_pair_request, prepare_multiburst_request
from .multiburst_runner import assemble_multiburst_pair
from .safe_validation import extract_and_validate, validate_safe, validate_multiburst_safe, validate_multiburst_pair
from .diagnostics import doctor, live_check
from .providers.cdse import CdseClient, CdseCredentials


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


def main() -> None:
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
        help='Explicitly retrieve and assemble one prepared ASF pair via burst2safe, then validate both SAFEs')
    assemble_pair.add_argument('plan',type=Path,help='Integrity-checked PREPARED_METADATA_ONLY subset JSON')
    assemble_pair.add_argument('--stack',type=int,default=0)
    assemble_pair.add_argument('--reference-epoch',type=int,required=True)
    assemble_pair.add_argument('--secondary-epoch',type=int,required=True)
    assemble_pair.add_argument('--output-dir',type=Path,required=True,
        help='New directory for both SAFE products; existing paths are refused')
    assemble_pair.add_argument('--executable',default='burst2safe',
        help='burst2safe executable name or path in an isolated SAR environment')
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
    args=parser.parse_args()
    try:
        settings=load_settings(args.config)
        configure_logging(settings.log_level)
        if args.command=="search":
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
        elif args.command=='prepare-multiburst-pair':
            plan=json.loads(args.plan.read_text(encoding='utf-8'))
            result=prepare_multiburst_pair_request(
                plan,args.stack,args.reference_epoch,args.secondary_epoch,args.output_dir,
                executable=args.executable).model_dump()
        elif args.command=='assemble-multiburst-pair':
            plan=json.loads(args.plan.read_text(encoding='utf-8'))
            result=assemble_multiburst_pair(
                plan,args.stack,args.reference_epoch,args.secondary_epoch,args.output_dir,args.output,
                executable=args.executable,settings=load_download_settings(args.config))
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
        elif args.command=='validate-multiburst-pair':
            plan=json.loads(args.plan.read_text(encoding='utf-8'))
            request=prepare_multiburst_pair_request(
                plan,args.stack,args.reference_epoch,args.secondary_epoch,'.')
            product_by_id={item.get('granule_id'):Scene.model_validate(item) for item in plan['burst_products']}
            reference=[product_by_id[granule_id] for granule_id in request.reference.granule_ids]
            secondary=[product_by_id[granule_id] for granule_id in request.secondary.granule_ids]
            result=validate_multiburst_pair(
                args.reference_safe,args.secondary_safe,reference,secondary,
                settings=load_download_settings(args.config))
        elif args.command=='validate-burst-archive':
            expected=Scene.model_validate_json(args.expected_scene.read_text(encoding='utf-8'))
            result=extract_and_validate(args.archive,args.output,expected,load_download_settings(args.config))
            print(json.dumps(result,indent=2,ensure_ascii=False))
            return
        elif args.command=='doctor': result=doctor()
        elif args.command=='live-check':
            report=live_check(args.request,args.output,settings,get_one_burst=args.download_one_burst,
                              download_settings=load_download_settings(args.config))
            print(str(args.output/'validation.json'))
            if report['status']!='PASSED':
                parser.exit(1,'Live validation failed; inspect validation.json and catalogue_runs. No fallback data.\n')
            return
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
