# Вихідні фрагменти p04

Рядки належать незміненому архіву з SHA256 31e6d7ea814f4824425bd5084911878f508bec50f42ef94a70a7d870f00ac0d0. Великі range подані повністю для перевірки контексту; це не patch.

## D01. CLI може перезаписати вхідний SAFE власним звітом

### `src/insar_monitor/cli.py:284-300`
```text
284:         elif args.command=='validate-safe':
285:             result=validate_safe(args.safe_dir,settings=load_download_settings(args.config))
286:         elif args.command=='validate-multiburst-safe':
287:             plan=json.loads(args.plan.read_text(encoding='utf-8'))
288:             request=prepare_multiburst_request(plan,args.stack,args.epoch,'.')
289:             wanted=set(request.granule_ids)
290:             scenes=[Scene.model_validate(item) for item in plan['burst_products'] if item.get('granule_id') in wanted]
291:             by_id={scene.granule_id:scene for scene in scenes}
292:             ordered=[by_id[granule_id] for granule_id in request.granule_ids]
293:             result=validate_multiburst_safe(args.safe_dir,ordered,settings=load_download_settings(args.config))
294:         elif args.command in {'validate-multiburst-pair','inspect-multiburst-aoi-support'}:
295:             plan=json.loads(args.plan.read_text(encoding='utf-8'))
296:             request=prepare_multiburst_pair_request(
297:                 plan,args.stack,args.reference_epoch,args.secondary_epoch,'.')
298:             product_by_id={item.get('granule_id'):Scene.model_validate(item) for item in plan['burst_products']}
299:             reference=[product_by_id[granule_id] for granule_id in request.reference.granule_ids]
300:             secondary=[product_by_id[granule_id] for granule_id in request.secondary.granule_ids]
```

### `src/insar_monitor/cli.py:347-400`
```text
347:         elif args.command=='verify-raster-report':
348:             from .raster_diagnostics import verify_raster_report
349:             result=verify_raster_report(args.report,args.input_root)
350:             protected=[args.report.resolve(),*[Path(item['path']).resolve() for item in result['input_checks']]]
351:             if args.output.resolve() in protected:
352:                 raise ValueError('Verification output must not overwrite its report or evidence inputs')
353:             atomic_json(args.output,result)
354:             print(str(args.output))
355:             if result['failed_input_checks']:
356:                 parser.exit(1,'Raster report inputs changed or are missing; inspect the verification report.\n')
357:             return
358:         elif args.command=='doctor': result=doctor()
359:         elif args.command=='live-check':
360:             report=live_check(args.request,args.output,settings,get_one_burst=args.download_one_burst,
361:                               download_settings=load_download_settings(args.config))
362:             print(str(args.output/'validation.json'))
363:             if report['status']!='PASSED':
364:                 parser.exit(1,'Live validation failed; inspect validation.json and catalogue_runs. No fallback data.\n')
365:             return
366:         elif args.command == 'cdse-search':
367:             aoi_document = None
368:             if args.aoi_json:
369:                 aoi_document = json.loads(args.aoi_json.read_text(encoding='utf-8'))
370:                 if isinstance(aoi_document, dict) and 'aoi' in aoi_document:
371:                     aoi_document = aoi_document['aoi']
372:             with CdseClient(settings=load_download_settings(args.config)) as provider:
373:                 result = [item.model_dump() for item in provider.search_bursts(
374:                     parent_product_name=args.parent_product_name,
375:                     start=_cdse_datetime(args.start), end=_cdse_datetime(args.end),
376:                     polarization=args.polarization, swath=args.swath,
377:                     orbit_direction=args.orbit_direction, platform=args.platform,
378:                     relative_orbit=args.relative_orbit, burst_id=args.burst_id,
379:                     absolute_burst_id=args.absolute_burst_id, aoi=aoi_document, top=args.top,
380:                 )]
381:             atomic_json(args.output, {'provider': 'CDSE', 'bursts': result})
382:             print(str(args.output))
383:             return
384:         elif args.command == 'cdse-download-burst':
385:             with CdseClient(credentials=_cdse_credentials(), settings=load_download_settings(args.config)) as provider:
386:                 result = provider.download_burst(args.burst_id, args.output)
387:             print(json.dumps(result, indent=2, ensure_ascii=False))
388:             return
389:         elif args.command == 'cdse-download-orbit-pair':
390:             with CdseClient(credentials=_cdse_credentials(), settings=load_download_settings(args.config)) as provider:
391:                 result = provider.download_orbit_pair(args.ascending_id, args.descending_id, args.output_dir)
392:             print(json.dumps(result, indent=2, ensure_ascii=False))
393:             if result['status'] != 'CDSE_ORBIT_PAIR_RECEIVED':
394:                 parser.exit(1, 'CDSE orbit pair is incomplete; keep successful archives and retry failed UUIDs individually.\n')
395:             return
396:         else:
397:             result=acquire_epoch(json.loads(args.plan.read_text(encoding="utf-8")),args.stack,args.epoch,args.output)
398:             print(json.dumps(result,indent=2));return
399:         atomic_json(args.output,result)
400:         print(str(args.output))
```

### `src/insar_monitor/provenance.py:18-28`
```text
18: def atomic_json(path: Path, value: Any) -> None:
19:     path.parent.mkdir(parents=True, exist_ok=True)
20:     tmp = path.with_name(path.name + f".{uuid.uuid4().hex}.tmp")
21:     try:
22:         with tmp.open("xb") as f:
23:             f.write(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False).encode())
24:             f.flush()
25:             os.fsync(f.fileno())
26:         os.replace(tmp, path)
27:     finally:
28:         tmp.unlink(missing_ok=True)
```

## D02. Execution-completed оголошується раніше за перевірку результатів

### `scripts/run_same_platform_geometric_phase.py:60-76`
```text
60:     path = control.root / "geometric-phase.xml"
61:     control.graph(path,nodes)
62:     result={"status":"FAILED","scientific_readiness":"NOT_VALIDATED","network_nodes":[],"graph_sha256":control.file_sha256(path),"input_sha256":{p:control.file_sha256(Path(p)) for p in (reference,secondary,dem)},"scope":"LOCAL_GEOMETRIC_PHASE_DIAGNOSTIC_NOT_PRODUCTION_P1_2","point_scope":args.scope,"region_xywh":[int(x) for x in region.split(",")]}
63:     result["reference_original_eof_metadata_copy"]=reference_copy
64:     try:
65:         result["execution"]=control.run(path,control.root/"geometric-phase.log",time.monotonic()+900)
66:         result["status"]="GEOMETRIC_PHASE_CONTROL_COMPLETED_NOT_PHASE_ACCEPTED"
67:         result["output_sha256"]={p.name:control.file_sha256(p) for p in control.root.glob("*.dim")}
68:     except Exception as error:
69:         result["error"]=str(error)
70:     control.atomic_json(control.root/"execution.json",result)
71:     print(json.dumps(result))
72:     if result["status"]=="FAILED":
73:         raise SystemExit(1)
74: 
75: if __name__ == "__main__":
76:     main()
```

### `scripts/run_calern_three_burst_esd_control.py:69-82`
```text
69:         c.graph(xml,[("Reference","Read",[],{"file":str(inputs[0])}),("Secondary","Read",[],{"file":str(inputs[1])}),("Geometry","Back-Geocoding",["Reference","Secondary"],params),("ESD","Enhanced-Spectral-Diversity",["Geometry"],esd),("Crop","Subset",["ESD"],{"region":"11600,0,800,4494","copyMetadata":"true"}),("Write","Write",["Crop"],{"file":str(target),"formatName":"BEAM-DIMAP"})])
70:         graph=ET.parse(xml);graph.find("node[@id='ESD']/sources/sourceProduct").tag="source";graph.write(xml,encoding="utf-8",xml_declaration=True)
71:         report["graph_sha256"]=m.digest(xml);run(xml,OUT/"esd.log",deadline)
72:         report.update(status="NATIVE_CALERN_THREE_BURST_ESD_CONTROL_COMPLETED_NOT_SCIENTIFICALLY_ACCEPTED",output_dimap_sha256=m.digest(target),parameters=params)
73:         report["native_shift_files"]={}
74:         for axis in ("range","azimuth"):
75:             src=HOME/".snap/var/log"/f"IW1_{axis}_shifts.json";dst=OUT/src.name
76:             data=json.loads(src.read_text());assert set(data)=={"IW1_VV_mst_10Aug2019_IW1_VV_slv1_22Aug2019"}
77:             shutil.copyfile(src,dst);report["native_shift_files"][axis]=dict(value_pixels=next(iter(data.values())),sha256=m.digest(dst))
78:     except Exception as exc:report.update(error_type=type(exc).__name__,error=str(exc))
79:     (OUT/"execution.json").write_text(json.dumps(report,indent=2)+"\n",encoding="utf-8")
80:     print(json.dumps({"status":report["status"],"error":report.get("error")}))
81:     return 1 if report["status"]=="FAILED" else 0
82: if __name__=="__main__":raise SystemExit(main())
```

### `scripts/continue_same_platform_snap_control.py:29-44`
```text
29:     path = control.root / "back-geocoding-aoi.xml"
30:     graph.write(path, encoding="utf-8", xml_declaration=True)
31:     result = {"status":"FAILED", "scientific_readiness":"NOT_VALIDATED", "reused_read_evidence":str(previous / "execution.json"), "source_equality_sha256":control.file_sha256(previous / "source-equality.json"), "graph_sha256":control.file_sha256(path), "scope":"LOCAL_SAME_PLATFORM_AOI_DIAGNOSTIC_NOT_P1_2", "network_nodes":[]}
32:     try:
33:         result["execution"] = control.run(path, control.root / "back-geocoding.log", time.monotonic()+900)
34:         result["status"] = "BACK_GEOCODING_COMPLETED_NOT_PHASE_ACCEPTED"
35:         result["output_sha256"] = control.file_sha256(control.root / "back-geocoded-aoi.dim")
36:     except Exception as error:
37:         result["error"] = str(error)
38:     control.atomic_json(control.root / "execution.json",result)
39:     print(json.dumps(result))
40:     if result["status"] == "FAILED":
41:         raise SystemExit(1)
42: 
43: if __name__ == "__main__":
44:     main()
```

## D03. CLI порівняння parent-SLC повертає 0 навіть при розбіжностях

### `scripts/compare_parent_slc_bursts.py:1002-1048`
```text
1002: def main(argv: list[str] | None = None) -> int:
1003:     parser = argparse.ArgumentParser(description=__doc__)
1004:     root = Path(__file__).resolve().parents[1]
1005:     parser.add_argument("--inputs", type=Path, default=root / "work/parent-slcs-range-probe-inputs-20261010.json")
1006:     parser.add_argument("--probe", type=Path, default=root / "work/parent-slcs-range-probe-20261010.json")
1007:     parser.add_argument("--catalogue", type=Path, default=root / "work/runs/6be2e6be30f84390b7f0e65f39e32f7d/response-0000.json")
1008:     parser.add_argument("--reference-comparison", type=Path, default=root / "work/burst-source-comparison-reference-20261010.json")
1009:     parser.add_argument("--secondary-comparison", type=Path, default=root / "work/burst-source-comparison-secondary-20261010.json")
1010:     parser.add_argument("--output", type=Path, default=root / "work/parent-slcs-burst-sample-comparison-20261010.json")
1011:     args = parser.parse_args(argv)
1012:     try:
1013:         result = run(args)
1014:         args.output.parent.mkdir(parents=True, exist_ok=True)
1015:         args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
1016:         partial_path = args.output.with_name(args.output.stem + ".partial" + args.output.suffix)
1017:         if partial_path.exists():
1018:             partial_path.unlink()
1019:     except CompareError as exc:
1020:         print(str(exc), file=sys.stderr)
1021:         partial_path = args.output.with_name(args.output.stem + ".partial" + args.output.suffix)
1022:         if partial_path.exists():
1023:             print(f"Partial progress report: {partial_path}", file=sys.stderr)
1024:         return 2
1025:     except KeyError as exc:
1026:         frame = traceback.extract_tb(exc.__traceback__)[-1]
1027:         missing_key = repr(exc.args[0]) if exc.args else "<unknown>"
1028:         print(
1029:             f"Comparison stopped: unexpected missing field {missing_key} "
1030:             f"at {Path(frame.filename).name}:{frame.lineno}.",
1031:             file=sys.stderr,
1032:         )
1033:         partial_path = args.output.with_name(args.output.stem + ".partial" + args.output.suffix)
1034:         if partial_path.exists():
1035:             print(f"Partial progress report: {partial_path}", file=sys.stderr)
1036:         return 1
1037:     except Exception as exc:
1038:         print(f"Comparison stopped safely ({type(exc).__name__}); credentials were not displayed.", file=sys.stderr)
1039:         partial_path = args.output.with_name(args.output.stem + ".partial" + args.output.suffix)
1040:         if partial_path.exists():
1041:             print(f"Partial progress report: {partial_path}", file=sys.stderr)
1042:         return 1
1043:     print(f"Status: {result['status']}")
1044:     print(f"Complex samples compared: {result['complex_samples_compared']}")
1045:     print(f"Mismatching complex samples: {result['mismatching_complex_samples']}")
1046:     print(f"Measurement range bytes: {result['measurement_bytes_read']} / {result['measurement_transfer_bytes_upper_bound']}")
1047:     print(f"Report: {args.output}")
1048:     return 0
```

### `scripts/check_bounded_xml_resume.py:77-102`
```text
77:         receipt = transport.fetch_asset(scene, "xml")
78:         equal = receipt["sha256"] == expected_hash
79:         resume_proven = diagnostics["interruption_injected"] and receipt.get("resumed_from_bytes", 0) > 0
80:         result = {"status": "PASSED" if equal and resume_proven else "INCOMPLETE_LIVE_RESUME_EVIDENCE",
81:             "scope": "ONE_XML_METADATA_ONLY_NOT_SCIENTIFIC_VALIDATION", "granule_id": scene.granule_id,
82:             "metadata_sha256_matches_retained": equal, "range_resume_proven": resume_proven,
83:             "diagnostics": diagnostics, "response_body_budget": transport.response_budget.receipt(),
84:             "request_count": transport.request_count, "tiff_or_slc_downloads": 0,
85:             "scientific_readiness": "NOT_VALIDATED"}
86:         atomic_json(root / "result.json", result)
87:         print(json.dumps({"status": result["status"], "report": str(root / "result.json")}))
88:     except Exception as error:
89:         atomic_json(root / "result.json", {"status": "FAILED", "error_type": type(error).__name__,
90:             "credential_mode": transport.credentials.mode,
91:             "auth_details": error.safe_details() if isinstance(error, AuthenticationRequired) else None,
92:             "error": "Bounded metadata check failed; inspect local configuration/provider access without sharing secrets",
93:             "response_body_budget": transport.response_budget.receipt(), "diagnostics": diagnostics,
94:             "tiff_or_slc_downloads": 0, "scientific_readiness": "NOT_VALIDATED"})
95:         print(json.dumps({"status": "FAILED", "report": str(root / "result.json"), "error_type": type(error).__name__}))
96:         raise SystemExit(1) from None
97:     finally:
98:         transport.close()
99: 
100: 
101: if __name__ == "__main__":
102:     main()
```

### `scripts/p11_metadata_preflight_20261012.py:143-162`
```text
143:         report["total_requests_including_auth"] = downloader.request_count
144:         report["response_body_budget"] = budget.receipt()
145:         report["orbit_coverage_checks"] = _orbit_coverage(parents, report["esa_directory_listings"])
146:         report["elapsed_seconds"] = round(time.monotonic() - started, 3)
147:         report["scientific_readiness"] = "NOT_VALIDATED"
148:         report["status"] = "METADATA_PREFLIGHT_COMPLETE" if not report["errors"] else "METADATA_PREFLIGHT_PARTIAL"
149:     except Exception as exc:
150:         report["status"] = "METADATA_PREFLIGHT_PARTIAL"
151:         report["errors"].append(f"{type(exc).__name__}: {_safe_error(exc)}")
152:         report["total_requests_including_auth"] = downloader.request_count
153:         report["response_body_budget"] = budget.receipt()
154:         report["elapsed_seconds"] = round(time.monotonic() - started, 3)
155:     finally:
156:         downloader.close()
157:     out = REPO / "work/p11-metadata-preflight-20261012.json"
158:     atomic_json(out, report)
159:     print(json.dumps({"status": report["status"], "requests": report.get("total_requests_including_auth", 0),
160:                       "body_bytes": report.get("response_body_budget", {}).get("consumed_bytes", 0),
161:                       "elapsed_seconds": report.get("elapsed_seconds"), "report": str(out)}, ensure_ascii=False))
162:     return 0
```

## D04. AOI coverage рахується за bursts, які вже відкинуті з плану

### `src/insar_monitor/subset.py:38-87`
```text
38:         slc_ids={p.granule_id.removesuffix("-SLC").removesuffix(".SAFE") for p in discovery.products
39:                  if p.stack_key==stack["stack_key"]}
40:         for product in b.products:
41:             if product.stack_key!=stack["stack_key"] or product.acquisition_id not in expected[stack["stack_key"]]:
42:                 rejections.append({"granule_id":product.granule_id,"reason":"NOT_IN_SELECTED_SLC_ACQUISITIONS"})
43:                 continue
44:             if not product.parent_slc_id or product.parent_slc_id not in slc_ids:
45:                 rejections.append({"granule_id":product.granule_id,"reason":"PARENT_SLC_NOT_VERIFIED"})
46:                 errors.append("PARENT_SLC_NOT_VERIFIED")
47:                 continue
48:             products.append(product)
49:     merged=DiscoveryResult(query=discovery.query,processing_aoi=area,products=products,rejected=rejections,
50:                            catalogue_complete=True,metadata_valid=True,query_kind="BURST")
51:     plan=build_burst_plan(merged)
52:     plan.pop("manifest_hash")
53:     by_epoch=defaultdict(list)
54:     for p in products: by_epoch[(p.stack_key,p.acquisition_id)].append(p)
55:     epoch_checks=[]
56:     target, processing=parse_aoi(discovery.query.aoi),parse_aoi(area)
57:     threshold=discovery.query.stack_policy.min_coverage_fraction
58:     for key, epochs in sorted(expected.items()):
59:         for aid, metadata in sorted(epochs.items()):
60:             members=by_epoch[(key,aid)]
61:             footprint=unary_union([shape(p.footprint) for p in members])
62:             tc,pc=coverage_fraction(footprint,target),coverage_fraction(footprint,processing)
63:             problems=[]
64:             if not members: problems.append("MISSING_ACQUISITION_BURSTS")
65:             if tc+1e-10<threshold or pc+1e-10<threshold: problems.append("INSUFFICIENT_BURST_FOOTPRINT_COVERAGE")
66:             if any(not p.url for p in members): problems.append("MISSING_BURST_URL")
67:             # Every planned swath layout must be present at every selected epoch.
68:             swath_epochs=[e for s in plan["stacks"] if s["stack_key"]==key for e in s["epochs"] if e["acquisition_id"]==aid]
69:             swath_count=sum(s["stack_key"]==key for s in plan["stacks"])
70:             if len(swath_epochs)!=swath_count or any(not e["complete_burst_set"] for e in swath_epochs):
71:                 problems.append("INCONSISTENT_BURST_LAYOUT")
72:             epoch_checks.append({"stack_key":key,"acquisition_id":aid,"target_coverage_fraction":tc,
73:                                  "processing_coverage_fraction":pc,"problems":problems})
74:             errors.extend(problems)
75:     # Consecutive burstIndex is checkable only inside a single parent SAFE.
76:     # Cross-slice contiguity needs annotations and is explicitly pending.
77:     for stack in plan["stacks"]:
78:         for epoch in stack["epochs"]:
79:             members=[p for p in products if p.stack_key==stack["stack_key"] and
80:                      p.subswath==stack["subswath"] and p.acquisition_id==epoch["acquisition_id"]]
81:             parents={p.parent_slc_id for p in members}
82:             indices=sorted({p.burst_index for p in members if p.burst_index is not None})
83:             if len(parents)==1 and len(indices)==len(members):
84:                 status="CONSECUTIVE_WITHIN_PARENT" if not indices or indices[-1]-indices[0]+1==len(indices) else "NONCONTIGUOUS_WITHIN_PARENT"
85:             else: status="ANNOTATION_CHECK_REQUIRED"
86:             epoch["contiguity_status"]=status
87:             if status=="NONCONTIGUOUS_WITHIN_PARENT": errors.append(status)
```

### `src/insar_monitor/planning.py:1-82`
```text
1: """Burst acquisition planning. No mixing of tracks or silently shrinking burst sets."""
2: from __future__ import annotations
3: 
4: import hashlib
5: import json
6: from collections import defaultdict
7: from datetime import datetime, timezone
8: from typing import Any
9: 
10: from .models import DiscoveryResult, Scene
11: 
12: 
13: def canonical_hash(value: Any) -> str:
14:     return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()
15: 
16: 
17: def _preferred(scene: Scene) -> tuple:
18:     return (scene.processing_date or datetime.min.replace(tzinfo=timezone.utc), scene.granule_id)
19: 
20: 
21: def build_burst_plan(discovery: DiscoveryResult) -> dict[str, Any]:
22:     if not discovery.catalogue_complete:
23:         raise ValueError("Cannot plan from a truncated catalogue")
24:     if not discovery.metadata_valid:
25:         raise ValueError("Cannot plan from invalid provider metadata")
26:     if any(s.product_type != "BURST" for s in discovery.products):
27:         raise ValueError("Burst planning needs BURST results, not full SLC scene footprints")
28:     groups: dict[tuple[str, str], list[Scene]] = defaultdict(list)
29:     for scene in discovery.products:
30:         if not scene.full_burst_id or not scene.subswath:
31:             raise ValueError("Missing burst identity")
32:         # Plan independent swaths. Their eventual phase mosaicking is an engine-level task.
33:         groups[(scene.stack_key, scene.subswath)].append(scene)
34:     stacks = []
35:     discarded = []
36:     for (stack_key, swath), scenes in sorted(groups.items()):
37:         by_acquisition: dict[str, dict[str, Scene]] = defaultdict(dict)
38:         required = sorted({s.full_burst_id for s in scenes})
39:         for s in scenes:
40:             existing = by_acquisition[s.acquisition_id].get(s.full_burst_id)
41:             if existing is None:
42:                 by_acquisition[s.acquisition_id][s.full_burst_id] = s
43:             else:
44:                 chosen, rejected = sorted([existing, s], key=_preferred, reverse=True)
45:                 by_acquisition[s.acquisition_id][s.full_burst_id] = chosen
46:                 discarded.append({"granule_id": rejected.granule_id, "reason": "Alternative processing of same burst/acquisition"})
47:         epochs = []
48:         for acquisition_id, available in sorted(by_acquisition.items()):
49:             chosen = sorted(available.values(), key=lambda s: (s.acquired_at, s.granule_id))
50:             missing = sorted(set(required) - set(available))
51:             warnings = ["VALID_SAMPLES_AND_CONTIGUITY_NOT_VALIDATED", "ESD_OVERLAP_NOT_VALIDATED"]
52:             if len(required) < 2:
53:                 warnings.append("SINGLE_BURST: NESD overlap support is absent; expand plan or validate alternative coregistration")
54:             epochs.append({
55:                 "acquisition_id": acquisition_id, "acquired_at": min(s.acquired_at for s in chosen).isoformat(),
56:                 "granule_ids": [s.granule_id for s in chosen], "missing_full_burst_ids": missing,
57:                 "complete_burst_set": not missing,
58:                 "known_slc_bytes": sum(s.size_bytes or 0 for s in chosen),
59:                 "unknown_size_count": sum(s.size_bytes is None for s in chosen),
60:                 "warnings": warnings,
61:             })
62:         epochs.sort(key=lambda e: e["acquired_at"])
63:         stacks.append({
64:             "stack_key": stack_key, "subswath": swath, "required_full_burst_ids": required,
65:             "epochs": epochs, "complete_acquisition_count": sum(e["complete_burst_set"] for e in epochs),
66:             "platforms": sorted({s.platform for s in scenes}),
67:             "scientific_readiness": "NOT_VALIDATED",
68:         })
69:     body = {
70:         "schema_version": "0.1", "kind": "acquisition_plan_not_deformation",
71:         "query": discovery.query.model_dump(mode="json"), "processing_aoi": discovery.processing_aoi,
72:         "stacks": stacks, "discarded": discarded, "catalogue_rejections": discovery.rejected,
73:         "provider": "ASF", "download_strategy": "burst2safe_explicit_granules",
74:         "full_slc_fallback_allowed": False,
75:         "warnings": [
76:             "Required burst IDs are a conservative UNION. Missing dates remain explicitly excluded.",
77:             "Single-swath plans are not mosaicked full-AOI products.",
78:             "Revalidate exact downloaded bursts, overlap, orbit/IPF compatibility and coverage before InSAR.",
79:         ],
80:     }
81:     body["manifest_hash"] = canonical_hash(body)
82:     return body
```

## D05. Preprocessing не зберігає інваріанти перевіреного стека

### `src/insar_monitor/processing/preprocessing.py:62-91`
```text
62: class Acquisition(BaseModel):
63:     model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
64:     acquisition_id: str = Field(min_length=1)
65:     scene_id: str = Field(min_length=1)
66:     platform: str = Field(pattern=r"^Sentinel-1[ABCD]$")
67:     mode: Literal["IW"]
68:     swath: str = Field(pattern=r"^IW[1-3]$")
69:     polarization: Literal["VV", "VH", "HH", "HV"]
70:     start_utc: datetime
71:     stop_utc: datetime
72:     burst_layout: list[str] = Field(min_length=1)
73:     assets: list[Asset] = Field(min_length=1)
74: 
75:     @field_validator("start_utc", "stop_utc")
76:     @classmethod
77:     def utc_only(cls, value: datetime) -> datetime:
78:         if value.tzinfo is None or value.utcoffset() is None:
79:             raise ValueError("UTC timestamp must include a timezone")
80:         return value.astimezone(timezone.utc)
81: 
82:     @model_validator(mode="after")
83:     def layout_has_exact_slc_assets(self) -> "Acquisition":
84:         if self.stop_utc <= self.start_utc:
85:             raise ValueError("stop_utc must be after start_utc")
86:         if len(set(self.burst_layout)) != len(self.burst_layout):
87:             raise ValueError("burst_layout contains duplicate burst IDs")
88:         slc_ids = [a.burst_id for a in self.assets if a.kind == "SLC_BURST"]
89:         if sorted(slc_ids) != sorted(self.burst_layout):
90:             raise ValueError("SLC_BURST assets must exactly match the declared burst_layout")
91:         return self
```

### `src/insar_monitor/processing/preprocessing.py:231-262`
```text
231:     @model_validator(mode="after")
232:     def unique_and_supported(self) -> "PreparationRequest":
233:         ids = [a.acquisition_id for a in self.acquisitions]
234:         if len(set(ids)) != len(ids):
235:             raise ValueError("duplicate acquisition_id")
236:         if len({c.acquisition_id for c in self.master_candidates}) != len(self.master_candidates):
237:             raise ValueError("duplicate master candidate")
238:         if len({c.key for c in self.master_criteria}) != len(self.master_criteria):
239:             raise ValueError("duplicate master criterion")
240:         if set(self.engine) != {"name", "version", "build_digest"}:
241:             raise ValueError("engine requires exactly name, version and build_digest")
242:         if not self.engine["name"].strip() or not self.engine["version"].strip() or not _SHA256.fullmatch(self.engine["build_digest"].lower()):
243:             raise ValueError("engine name/version and SHA-256 build_digest are required")
244:         if not any(m.purpose == "VALID_SAMPLE" for m in self.masks):
245:             raise ValueError("a VALID_SAMPLE mask is required")
246:         if self.dem.height_reference != self.expected_height_reference:
247:             if not (self.dem.height_reference == "ORTHOMETRIC_H"
248:                     and self.expected_height_reference == "ELLIPSOIDAL_H"
249:                     and self.geoid is not None):
250:                 raise ValueError("DEM height reference is incompatible with engine expectation")
251:             if self.geoid is not None and self.geoid.vertical_datum != self.dem.vertical_datum:
252:                 raise ValueError("geoid vertical datum does not match the DEM datum")
253:         if self.geoid is not None and self.geoid.asset.kind != "GEOID":
254:             raise ValueError("geoid asset kind must be GEOID")
255:         acquisition_ids = set(ids)
256:         if {c.acquisition_id for c in self.master_candidates} != acquisition_ids:
257:             raise ValueError("master_candidates must account for every acquisition exactly once")
258:         criterion_keys = {c.key for c in self.master_criteria}
259:         for candidate in self.master_candidates:
260:             if candidate.eligible and not criterion_keys.issubset(candidate.measured_criteria):
261:                 raise ValueError("eligible master candidate lacks a policy measurement")
262:         return self
```

### `src/insar_monitor/processing/preprocessing.py:357-372`
```text
357:     verified_acquisitions: list[dict[str, Any]] = []
358:     for acquisition in sorted(request.acquisitions, key=lambda a: a.acquisition_id):
359:         orbits = [o for o in request.orbits if o.platform == acquisition.platform
360:                   and o.valid_from_utc <= acquisition.start_utc
361:                   and o.valid_to_utc >= acquisition.stop_utc]
362:         if not orbits:
363:             raise PreparationError([_issue("ORBIT_COVERAGE_MISSING", f"acquisitions.{acquisition.acquisition_id}", "no precise orbit with matching platform covers the complete acquisition interval")])
364:         verified_scene_assets = []
365:         for index, asset in enumerate(acquisition.assets):
366:             item = _verified_asset(asset, root, f"acquisitions.{acquisition.acquisition_id}.assets[{index}]")
367:             verified_scene_assets.append(item)
368:         verified_acquisitions.append({
369:             **acquisition.model_dump(mode="json", exclude={"assets"}),
370:             "assets": verified_scene_assets,
371:             "compatible_orbit_ids": sorted(o.asset.identifier for o in orbits),
372:         })
```

## D06. Preprocessing приймає довільний CRS і вироджену affine-сітку

### `src/insar_monitor/processing/preprocessing.py:119-132`
```text
119: class RasterGrid(BaseModel):
120:     model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
121:     crs: str = Field(min_length=1)
122:     width: int = Field(gt=0)
123:     height: int = Field(gt=0)
124:     geotransform: list[float] = Field(min_length=6, max_length=6)
125:     grid_id: str = Field(min_length=1)
126: 
127:     @field_validator("geotransform")
128:     @classmethod
129:     def finite_transform(cls, value: list[float]) -> list[float]:
130:         if not all(math.isfinite(v) for v in value):
131:             raise ValueError("geotransform values must be finite")
132:         return value
```

### `src/insar_monitor/raster_support.py:24-38`
```text
24:     if (not isinstance(geotransform, (tuple, list)) or len(geotransform) != 6
25:             or any(isinstance(v, bool) or not isinstance(v, (int, float))
26:                    or not math.isfinite(v) for v in geotransform)):
27:         raise ValueError('Expected six finite affine coefficients')
28:     gt = tuple(float(v) for v in geotransform)
29:     determinant = gt[1]*gt[5] - gt[2]*gt[4]
30:     if not math.isfinite(determinant) or determinant == 0:
31:         raise ValueError('Degenerate raster affine transform')
32:     try:
33:         crs = CRS.from_user_input(raster_crs)
34:         if not (crs.is_projected or crs.is_geographic):
35:             raise ValueError('Raster CRS must be projected or geographic')
36:         transformer = Transformer.from_crs(crs, 4326, always_xy=True)
37:     except Exception as exc:
38:         raise ValueError('Invalid raster CRS') from exc
```

## D07. Multi-burst admission довіряє problems=[] замість порога coverage

### `src/insar_monitor/multiburst.py:143-154`
```text
143:     digest = plan.get("manifest_hash") if isinstance(plan, dict) else None
144:     if not digest or canonical_hash({k: v for k, v in plan.items() if k != "manifest_hash"}) != digest:
145:         raise MultiBurstPlanError("Plan integrity check failed")
146:     if (
147:         plan.get("schema_version") != "0.2"
148:         or plan.get("kind") != "acquisition_plan_not_deformation"
149:         or plan.get("provider") != "ASF"
150:         or plan.get("subset_status") != "PREPARED_METADATA_ONLY"
151:         or plan.get("preparation_errors")
152:         or plan.get("full_slc_fallback_allowed") is not False
153:     ):
154:         raise MultiBurstPlanError("A prepared ASF subset plan without errors/fallback is required")
```

### `src/insar_monitor/multiburst.py:198-210`
```text
198:     coverage_checks = [
199:         check for check in plan.get("epoch_coverage_checks", [])
200:         if check.get("stack_key") == stack.get("stack_key")
201:         and check.get("acquisition_id") == epoch.get("acquisition_id")
202:     ]
203:     if len(coverage_checks) != 1 or coverage_checks[0].get("problems"):
204:         raise MultiBurstPlanError("Epoch has no passing AOI footprint coverage check")
205:     coverage = {
206:         "target": coverage_checks[0].get("target_coverage_fraction"),
207:         "processing": coverage_checks[0].get("processing_coverage_fraction"),
208:     }
209:     if any(type(value) not in (float, int) or not 0 <= value <= 1 for value in coverage.values()):
210:         raise MultiBurstPlanError("Epoch AOI footprint coverage values are invalid")
```

## D08. Code provenance не бачить змін вкладених модулів

### `src/insar_monitor/provenance.py:31-33`
```text
31: def code_hash() -> str:
32:     files = sorted(Path(__file__).parent.glob("*.py"))
33:     return sha256(b"".join(p.name.encode()+b"\0"+p.read_bytes()+b"\0" for p in files))
```

## D09. Wheel і source мають різний код під однією версією

### `pyproject.toml:1-36`
```text
1: [build-system]
2: requires = ["setuptools>=68"]
3: build-backend = "setuptools.build_meta"
4: 
5: [project]
6: name = "insar-monitor"
7: version = "0.3.0"
8: description = "Sentinel-1 catalogue, stack screening and bounded single-burst SAFE ingestion"
9: readme = "README.md"
10: requires-python = ">=3.11"
11: dependencies = [
12:   "fastapi==0.128.2", "pydantic==2.13.4", "numpy==2.3.5",
13:   "httpx==0.28.1", "shapely==2.1.2", "pyproj==3.7.2",
14:   "uvicorn==0.48.0"
15: ]
16: 
17: [project.optional-dependencies]
18: io = ["tifffile==2026.5.15", "defusedxml==0.7.1"]
19: geodesy = ["scipy==1.17.0"]
20: test = ["pytest==9.0.2", "httpx==0.28.1"]
21: browser = ["playwright==1.63.0"]
22: snap-bridge = ["JPype1==1.6.0"]
23: 
24: [project.scripts]
25: insar-monitor = "insar_monitor.cli:main"
26: 
27: [tool.setuptools.packages.find]
28: where = ["src"]
29: 
30: [tool.pytest.ini_options]
31: pythonpath = ["src"]
32: testpaths = ["tests"]
33: markers = ["live: public ASF catalogue integration; opt-in and internet required"]
34: 
35: [tool.setuptools.package-data]
36: insar_monitor = ["web/*.html", "web/*.css", "web/*.js"]
```

### `src/insar_monitor/controlled_pair.py:20-36`
```text
20:     if output_dir.exists() or output_dir.is_symlink() or output_dir.is_junction():
21:         raise MultiBurstExecutionError("Controlled output must be new")
22:     if report_path.exists() or report_path.is_symlink() or report.is_relative_to(root):
23:         raise MultiBurstExecutionError("Report must be new and outside output")
24:     cache = settings.cache_dir.resolve()
25:     if cache.is_relative_to(root) or root.is_relative_to(cache):
26:         raise MultiBurstExecutionError("Input cache and output must be separate")
27:     pair = prepare_multiburst_pair_request(plan, stack, reference, secondary, root)
28:     if pair.reference.catalogued_burst_bytes + pair.secondary.catalogued_burst_bytes > settings.max_transfer_bytes and not offline:
29:         raise MultiBurstExecutionError("Selected catalogue estimate exceeds transfer cap")
30:     script = Path(__file__).resolve().parents[2] / "scripts/run_local2safe_offline.py"
31:     if not sar_python.is_file() or not script.is_file():
32:         raise MultiBurstExecutionError("Isolated SAR Python/offline local2safe script is missing")
33:     root.mkdir(parents=True)
34:     own = downloader is None
35:     transport = downloader or BurstAssetDownloader(settings, credentials=Credentials() if offline else None)
36:     deadline = time.monotonic() + settings.deadline_s
```

### `README.md:304-320`
```text
304: production PostgreSQL/PostGIS/queue/storage/workers, external datum/control integration,
305: ASC/DESC harmonization, calibrated product QA, results map/exports/hotspots і forecasting.
306: Їхні файли містять TODO і `IMPLEMENTED = False` (або comments/empty TS export), не mock logic.
307: 
308: ## Збірка й історичні докази
309: 
310: ```bash
311: python -m pip wheel --no-deps --no-build-isolation . --wheel-dir work/wheels
312: ```
313: 
314: Для локальної збірки потрібен setuptools із build-system pyproject.toml; звичайний pip install
315: може встановити його в isolated build environment. dist/ містить wheel цього handoff, але
316: для Codex джерелом істини є editable source tree, не встановлений wheel.
317: Docker recipe - deploy/Dockerfile; команда та обмеження - deploy/README.md.
318: 
319: reports/m0_baseline/, reports/qa/, reports/m02/ - історичні докази, не нові запуски.
320: Їхні manifests описують попередні snapshots. HANDOFF_CHECKSUMS.sha256 і reports/handoff/
```

## D10. Виконувані залежності приховані в ignored work/ і exec-generated code

### `scripts/check_calern_provider_deramp.py:1-12`
```text
1: """Bounded same-burst provider TOPS deramp check with original annotations."""
2: from pathlib import Path
3: import json,sys,subprocess,time,shutil
4: import numpy as np
5: REPO=Path(__file__).resolve().parents[1]
6: BASE=REPO/'work/paris-validation/calern-metadata-search'
7: sys.path[:0]=[str(BASE),str(REPO/'src')]
8: import run_calern_tops_deramp as m
9: from insar_monitor.sample_equality import _envi
10: 
11: def main():
12:     out=REPO/'work/cpd14';out.mkdir(exist_ok=False)
```

### `scripts/check_common_ground_radar_mapping.py:1-32`
```text
1: """Map retained model-derived reference ground points into secondary radar.
2: 
3: Sparse geometric diagnostic only: no observed registration or phase acceptance.
4: """
5: import hashlib
6: import json
7: from pathlib import Path
8: 
9: import numpy as np
10: from scipy.optimize import brentq
11: 
12: repo = Path(__file__).resolve().parents[1]
13: base = repo / "work/snap-windows-pair-20261009"
14: source = base / "audit_cross_epoch_official_eof_20261010.py"
15: report_path = base / "cross-epoch-official-eof-20261010.json"
16: output = repo / "work/common-ground-radar-mapping-v2-20261010.json"
17: 
18: 
19: def main():
20:     code = source.read_text(encoding="utf-8")
21:     # Reuse the retained diagnostic model without running its report-writing
22:     # section. The original inputs, report and rasters remain unchanged.
23:     context = {"__file__": str(source), "__name__": "retained_geometry_model"}
24:     exec(compile(code[:code.index("burst_models = {")], str(source), "exec"), context)
25:     report = json.loads(report_path.read_text(encoding="utf-8"))
26:     models = [context["open_parent_burst"](context["sec_parent_a"], 8), context["open_parent_burst"](context["sec_parent_b"], 0)]
27:     times, states, label, epoch = context["get_orbit"]("secondary")
28:     rows = []
29:     for sample in report["samples"]:
30:         index = 0 if sample["overlap_side"] == "first_burst" else 1
31:         model = models[index]
32:         point = sample["reference"]
```

### `scripts/run_official_orbit_geometry_diagnostic.py:1-44`
```text
1: """Replay retained range-Doppler diagnostic using original public EOF vectors.
2: 
3: Creates a separate reproducible script/report; no input rasters are modified.
4: """
5: from pathlib import Path
6: 
7: repo = Path(__file__).resolve().parents[1]
8: base = repo / "work/snap-windows-pair-20261009"
9: source = base / "audit_cross_epoch_range_doppler_20261010.py"
10: target = base / "audit_cross_epoch_official_eof_20261010.py"
11: orbit_root = repo / "work/precise-orbit-provenance-0df401101f3e4dc7beecc574b93805ae"
12: orbits = {side: next(orbit_root.glob(platform + "*.EOF")) for side, platform in (("reference", "S1B"), ("secondary", "S1A"))}
13: text = source.read_text(encoding="utf-8")
14: start = text.index("def load_orbit(")
15: end = text.index("\n\ndef load_dem()", start)
16: replacement = '''def load_orbit(path):
17:     side = "reference" if path.name.startswith("reference") else "secondary"
18:     paths = ORBIT_PATHS
19:     eof = _xml(Path(paths[side]), 8 * 1024 * 1024)
20:     nodes = eof.findall("Data_Block/List_of_OSVs/OSV")
21:     dates = [utc(n.findtext("UTC").removeprefix("UTC=")) for n in nodes]
22:     state = np.asarray([[float(n.findtext(k)) for k in ("X", "Y", "Z", "VX", "VY", "VZ")] for n in nodes])
23:     for node in nodes:
24:         for tag in ("X", "Y", "Z"):
25:             if node.find(tag).get("unit") != "m":
26:                 raise ValueError("Unexpected EOF position unit")
27:         for tag in ("VX", "VY", "VZ"):
28:             if node.find(tag).get("unit") != "m/s":
29:                 raise ValueError("Unexpected EOF velocity unit")
30:     times = np.asarray([(t-dates[0]).total_seconds() for t in dates])
31:     if len(dates) < 8 or not np.all(np.diff(times) > 0) or not np.all(np.isfinite(state)):
32:         raise ValueError("Invalid precise EOF vectors")
33:     return times, state, Path(paths[side]).name, dates[0]
34: '''
35: replacement = "ORBIT_PATHS = " + repr({k: str(v) for k, v in orbits.items()}) + "\n\n" + replacement
36: text = text[:start] + replacement + text[end:]
37: text = text.replace('base / "reference-orbit.dim",', 'Path(ORBIT_PATHS["reference"]),')
38: text = text.replace('base / "secondary-orbit.dim",', 'Path(ORBIT_PATHS["secondary"]),')
39: text = text.replace('cross-epoch-range-doppler-20261010.json', 'cross-epoch-official-eof-20261010.json')
40: text = text.replace("that date's labelled SNAP precise-orbit DIMAP", "that date's original official ESA precise EOF vectors")
41: text = text.replace('SNAP DIMAP vectors interpreted as ECEF metres and metres/second. Labels identify AUX_POEORB intervals, but original EOF archives are not present for independent authenticity verification.', 'Original public ESA AUX_POEORB vectors; position and velocity XML units verified. Same orbit filenames as retained DIMAP labels; hashes recorded separately. Orbit accuracy is not independently accepted.')
42: text = text.replace('SNAP DIMAP precise-orbit labels/time intervals were audited; original EOF archives and frame/unit provenance are not independently authenticated.', 'Official EOF archive source and hashes are recorded in the provenance report; external ground truth and orbit accuracy acceptance remain unavailable.')
43: target.write_text(text, encoding="utf-8")
44: print(target)
```

### `scripts/verify_controlled_pair_offline.py:1-54`
```text
1: """Import retained real TIFF/XML, then assemble through offline upstream local2safe."""
2: import json
3: import os
4: import sys
5: from pathlib import Path
6: 
7: repo = Path(__file__).resolve().parents[1]
8: sys.path.insert(0, str(repo / "src"))
9: from insar_monitor.burst_assets import BurstAssetDownloader
10: from insar_monitor.controlled_pair import assemble_controlled_pair
11: from insar_monitor.download_config import DownloadSettings
12: from insar_monitor.models import Scene
13: from insar_monitor.provenance import atomic_json
14: from insar_monitor.transfer import Credentials
15: from insar_monitor.multiburst import prepare_multiburst_pair_request
16: 
17: 
18: base = repo / "work/controlled-local2safe-v2-20261010"
19: if os.name == "nt":
20:     base = Path("\\\\?\\" + str(base.resolve()))
21: if base.exists():
22:     raise RuntimeError("Fresh evidence root required; existing results preserved")
23: base.mkdir()
24: settings = DownloadSettings(cache_dir=base / "inputs", max_unpacked_bytes=2*1024**3,
25:     max_transfer_bytes=1024**3, max_archive_bytes=512*1024**2,
26:     reserve_free_bytes=512*1024**2, deadline_s=900)
27: plan = json.loads((repo / "work/kyiv-pilot-2km-january-2021-2burst-subset.json").read_text(encoding="utf-8"))
28: first = repo / "work/kyiv-pilot-2km-ascending-keepfiles-20261010/reference"
29: second = Path(r"C:\Nick\insar\kyiv-secondary-keepfiles-20261010-r1")
30: transport = BurstAssetDownloader(settings, credentials=Credentials())
31: imports = []
32: pair = prepare_multiburst_pair_request(plan, 0, 0, 1, base / "pair")
33: selected = set(pair.reference.granule_ids) | set(pair.secondary.granule_ids)
34: try:
35:     for item in plan["burst_products"]:
36:         if item["granule_id"] not in selected:
37:             continue
38:         scene = Scene.model_validate(item)
39:         source = first if scene.granule_id.split("_")[3].startswith("20210101") else second
40:         for kind in ("tiff", "xml"):
41:             filename = scene.granule_id + ".tiff" if kind == "tiff" else scene.parent_slc_id + "_" + scene.polarization + ".xml"
42:             receipt = transport.import_local_asset(scene, kind, source / filename)
43:             imports.append({"granule": scene.granule_id, "kind": kind, "sha256": receipt["sha256"], "bytes": receipt["bytes"]})
44:     atomic_json(repo / "work/p11-controlled-input-import-20261010.json", {
45:         "status": "PASSED", "origin": "EXPLICIT_LOCAL_INPUT_COPY_NOT_LIVE_DOWNLOAD",
46:         "inputs": imports, "http_body_bytes": transport.response_budget.consumed})
47:     result = assemble_controlled_pair(plan, 0, 0, 1, base / "pair",
48:         repo / "work/p11-controlled-offline-pair-20261010.json",
49:         sar_python=Path(r"C:\Nick\envs\burst2safe\python.exe"),
50:         settings=settings, offline=True, downloader=transport)
51:     print(json.dumps({"status": result["status"], "body_bytes": result["response_body_budget"]["consumed_bytes"],
52:                       "input_bytes": result["input_cache_bytes"], "output_bytes": result["output_bytes"]}))
53: finally:
54:     transport.close()
```

### `.gitignore:24-34`
```text
24: *.SAFE/
25: *.tiff
26: *.tif
27: config.toml
28: data/
29: work/
30: node_modules/
31: .next/
32: frontend/dist/
33: .DS_Store
34: Thumbs.db
```

## D11. Timeout зупиняє parent, але залишає дочірній процес

### `src/insar_monitor/multiburst_runner.py:61-98`
```text
61: def _stop(process: subprocess.Popen) -> None:
62:     if process.poll() is not None:
63:         return
64:     process.terminate()
65:     try:
66:         process.wait(timeout=5)
67:     except subprocess.TimeoutExpired:
68:         process.kill()
69:         process.wait(timeout=5)
70: 
71: 
72: def _run_burst2safe(argv: list[str], output_root: Path, settings: DownloadSettings,
73:                     deadline: float) -> dict[str, Any]:
74:     started = time.monotonic()
75:     process = subprocess.Popen(
76:         argv, cwd=output_root, shell=False,
77:         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
78:     )
79:     try:
80:         while True:
81:             code = process.poll()
82:             if code is not None:
83:                 if code != 0:
84:                     raise MultiBurstExecutionError(
85:                         f"burst2safe failed with exit code {code}; output is retained for inspection"
86:                     )
87: 
88:             if time.monotonic() >= deadline:
89:                 raise MultiBurstExecutionError("Multi-burst pair exceeded the configured deadline; partial output was retained")
90:             current_bytes = _tree_bytes(output_root)
91:             if current_bytes > settings.max_unpacked_bytes:
92:                 raise MultiBurstExecutionError("Acquisition output exceeded max_unpacked_bytes; partial output was retained")
93:             if shutil.disk_usage(output_root).free < settings.reserve_free_bytes:
94:                 raise MultiBurstExecutionError("Disk reserve would be breached; partial output was retained")
95:             if code is not None:
96:                 return {"exit_code": code, "elapsed_seconds": round(time.monotonic() - started, 3)}
97:             time.sleep(min(1.0, max(0.05, deadline - time.monotonic())))
98:     except Exception:
```

### `scripts/run_calern_three_burst_esd_control.py:16-30`
```text
16:     with log.open("xb") as f:
17:         proc=subprocess.Popen([str(m.GPT),"-J-Xmx2G","-J-Dhttp.proxyHost=127.0.0.1","-J-Dhttp.proxyPort=9","-J-Dhttps.proxyHost=127.0.0.1","-J-Dhttps.proxyPort=9","-J-Duser.home="+str(HOME),"-J-Dsnap.userdir="+str(HOME/".snap"),str(xml),"-c","256M","-q","2"],cwd=OUT,stdin=subprocess.DEVNULL,stdout=f,stderr=subprocess.STDOUT)
18:         try:
19:             while proc.poll() is None:
20:                 used=sum(p.stat().st_size for p in OUT.rglob("*") if p.is_file())
21:                 if time.monotonic()>deadline or used>2147483648 or shutil.disk_usage(OUT).free<1073741824:raise RuntimeError("Geometry processing bound reached")
22:                 time.sleep(1)
23:             if proc.returncode:raise RuntimeError("SNAP failed; retained local log "+log.name)
24:         finally:
25:             if proc.poll() is None:
26:                 proc.terminate()
27:                 try:proc.wait(timeout=5)
28:                 except subprocess.TimeoutExpired:proc.kill();proc.wait(timeout=5)
29: def main():
30:     OUT.mkdir(exist_ok=False); deadline=time.monotonic()+900
```

## D12. ESD читає спільні sidecar logs без однозначного run binding

### `scripts/run_calern_three_burst_esd_control.py:14-30`
```text
14: HOME=m.ROOT/"tops-deramp-20261014/snap-home"
15: def run(xml,log,deadline):
16:     with log.open("xb") as f:
17:         proc=subprocess.Popen([str(m.GPT),"-J-Xmx2G","-J-Dhttp.proxyHost=127.0.0.1","-J-Dhttp.proxyPort=9","-J-Dhttps.proxyHost=127.0.0.1","-J-Dhttps.proxyPort=9","-J-Duser.home="+str(HOME),"-J-Dsnap.userdir="+str(HOME/".snap"),str(xml),"-c","256M","-q","2"],cwd=OUT,stdin=subprocess.DEVNULL,stdout=f,stderr=subprocess.STDOUT)
18:         try:
19:             while proc.poll() is None:
20:                 used=sum(p.stat().st_size for p in OUT.rglob("*") if p.is_file())
21:                 if time.monotonic()>deadline or used>2147483648 or shutil.disk_usage(OUT).free<1073741824:raise RuntimeError("Geometry processing bound reached")
22:                 time.sleep(1)
23:             if proc.returncode:raise RuntimeError("SNAP failed; retained local log "+log.name)
24:         finally:
25:             if proc.poll() is None:
26:                 proc.terminate()
27:                 try:proc.wait(timeout=5)
28:                 except subprocess.TimeoutExpired:proc.kill();proc.wait(timeout=5)
29: def main():
30:     OUT.mkdir(exist_ok=False); deadline=time.monotonic()+900
```

### `scripts/run_calern_three_burst_esd_control.py:69-81`
```text
69:         c.graph(xml,[("Reference","Read",[],{"file":str(inputs[0])}),("Secondary","Read",[],{"file":str(inputs[1])}),("Geometry","Back-Geocoding",["Reference","Secondary"],params),("ESD","Enhanced-Spectral-Diversity",["Geometry"],esd),("Crop","Subset",["ESD"],{"region":"11600,0,800,4494","copyMetadata":"true"}),("Write","Write",["Crop"],{"file":str(target),"formatName":"BEAM-DIMAP"})])
70:         graph=ET.parse(xml);graph.find("node[@id='ESD']/sources/sourceProduct").tag="source";graph.write(xml,encoding="utf-8",xml_declaration=True)
71:         report["graph_sha256"]=m.digest(xml);run(xml,OUT/"esd.log",deadline)
72:         report.update(status="NATIVE_CALERN_THREE_BURST_ESD_CONTROL_COMPLETED_NOT_SCIENTIFICALLY_ACCEPTED",output_dimap_sha256=m.digest(target),parameters=params)
73:         report["native_shift_files"]={}
74:         for axis in ("range","azimuth"):
75:             src=HOME/".snap/var/log"/f"IW1_{axis}_shifts.json";dst=OUT/src.name
76:             data=json.loads(src.read_text());assert set(data)=={"IW1_VV_mst_10Aug2019_IW1_VV_slv1_22Aug2019"}
77:             shutil.copyfile(src,dst);report["native_shift_files"][axis]=dict(value_pixels=next(iter(data.values())),sha256=m.digest(dst))
78:     except Exception as exc:report.update(error_type=type(exc).__name__,error=str(exc))
79:     (OUT/"execution.json").write_text(json.dumps(report,indent=2)+"\n",encoding="utf-8")
80:     print(json.dumps({"status":report["status"],"error":report.get("error")}))
81:     return 1 if report["status"]=="FAILED" else 0
```

### `src/insar_monitor/multiburst_runner.py:72-98`
```text
72: def _run_burst2safe(argv: list[str], output_root: Path, settings: DownloadSettings,
73:                     deadline: float) -> dict[str, Any]:
74:     started = time.monotonic()
75:     process = subprocess.Popen(
76:         argv, cwd=output_root, shell=False,
77:         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
78:     )
79:     try:
80:         while True:
81:             code = process.poll()
82:             if code is not None:
83:                 if code != 0:
84:                     raise MultiBurstExecutionError(
85:                         f"burst2safe failed with exit code {code}; output is retained for inspection"
86:                     )
87: 
88:             if time.monotonic() >= deadline:
89:                 raise MultiBurstExecutionError("Multi-burst pair exceeded the configured deadline; partial output was retained")
90:             current_bytes = _tree_bytes(output_root)
91:             if current_bytes > settings.max_unpacked_bytes:
92:                 raise MultiBurstExecutionError("Acquisition output exceeded max_unpacked_bytes; partial output was retained")
93:             if shutil.disk_usage(output_root).free < settings.reserve_free_bytes:
94:                 raise MultiBurstExecutionError("Disk reserve would be breached; partial output was retained")
95:             if code is not None:
96:                 return {"exit_code": code, "elapsed_seconds": round(time.monotonic() - started, 3)}
97:             time.sleep(min(1.0, max(0.05, deadline - time.monotonic())))
98:     except Exception:
```

## D13. Невдалий local asset import залишає непоновлюваний cache entry

### `src/insar_monitor/burst_assets.py:36-74`
```text
36:     def import_local_asset(self, scene, kind, source: Path):
37:         """Explicit local cache import; source is copied, never modified."""
38:         url, filename, root = self._spec(scene, kind)
39:         if source.is_symlink() or source.is_junction() or not source.is_file():
40:             raise IntegrityError("Local input source is missing or linked")
41:         limit = min(self.settings.max_archive_bytes, self.settings.max_xml_bytes) if kind == "xml" else self.settings.max_archive_bytes
42:         if source.stat().st_size > limit:
43:             raise DownloadError("Local input exceeds asset quota")
44:         if root.is_symlink() or root.is_junction():
45:             raise IntegrityError("Linked input cache refused")
46:         if root.exists():
47:             return self.fetch_asset(scene, kind, offline=True)
48:         root.mkdir(parents=True)
49:         final = root / ("asset." + kind)
50:         temporary = root / "import.part"
51:         check_disk(root, source.stat().st_size, self.settings.reserve_free_bytes)
52:         deadline = time.monotonic() + self.settings.deadline_s
53:         digest = hashlib.sha256()
54:         count = 0
55:         with source.open("rb") as inp, temporary.open("xb") as out:
56:             while block := inp.read(1024**2):
57:                 count += len(block)
58:                 if count > limit or time.monotonic() >= deadline:
59:                     raise DownloadError("Local cache import exceeded quota/deadline")
60:                 check_disk(root, len(block), self.settings.reserve_free_bytes)
61:                 out.write(block)
62:                 digest.update(block)
63:             out.flush()
64:             os.fsync(out.fileno())
65:         self.kind = kind
66:         self._verify_payload(temporary)
67:         if file_sha256(source) != digest.hexdigest():
68:             raise IntegrityError("Source changed during cache import")
69:         os.replace(temporary, final)
70:         receipt = {"status": self.completion_status, "source_url": url, "filename": filename,
71:                    "bytes": count, "sha256": digest.hexdigest(), "etag": None,
72:                    "origin": "EXPLICIT_LOCAL_INPUT_COPY_NOT_LIVE_DOWNLOAD"}
73:         atomic_json(root / "receipt.json", receipt)
74:         return {**receipt, "path": str(final), "cache_hit": True}
```

## D14. CDSE metadata перетворює некоректні числа й приймає непослідовні дати

### `src/insar_monitor/providers/cdse.py:136-193`
```text
136:     def from_record(cls, record: dict[str, Any]) -> "CdseBurst":
137:         required = ("Id", "Name", "ParentProductName", "PlatformSerialIdentifier",
138:                     "BurstId", "SwathIdentifier", "PolarisationChannels")
139:         if not isinstance(record, dict) or any(not record.get(key) for key in required):
140:             raise CdseProtocolError("CDSE burst record is missing required identity fields",
141:                                     reason_code="CDSE_INVALID_BURST_METADATA", stage="CDSE_CATALOGUE")
142:         try:
143:             UUID(str(record["Id"]))
144:             burst_id = int(record["BurstId"])
145:             absolute = None if record.get("AbsoluteBurstId") is None else int(record["AbsoluteBurstId"])
146:             relative = None if record.get("RelativeOrbitNumber") is None else int(record["RelativeOrbitNumber"])
147:         except (TypeError, ValueError):
148:             raise CdseProtocolError("CDSE burst record has invalid identity values",
149:                                     reason_code="CDSE_INVALID_BURST_METADATA", stage="CDSE_CATALOGUE") from None
150: 
151:         swath = str(record["SwathIdentifier"]).upper()
152:         polarization = str(record["PolarisationChannels"]).upper()
153:         platform = str(record["PlatformSerialIdentifier"]).upper()
154:         direction = record.get("OrbitDirection")
155:         direction = None if direction is None else str(direction).upper()
156:         if swath not in _SWATHES or polarization not in _POLARIZATIONS or platform not in {"A", "B", "C", "D"}:
157:             raise CdseProtocolError("CDSE burst record has unsupported mode, platform or polarization",
158:                                     reason_code="CDSE_INVALID_BURST_METADATA", stage="CDSE_CATALOGUE")
159:         if direction is not None and direction not in _DIRECTIONS:
160:             raise CdseProtocolError("CDSE burst record has invalid orbit direction",
161:                                     reason_code="CDSE_INVALID_BURST_METADATA", stage="CDSE_CATALOGUE")
162:         content_date = record.get("ContentDate") or {}
163:         return cls(
164:             id=str(record["Id"]), name=str(record["Name"]),
165:             parent_product_name=str(record["ParentProductName"]),
166:             platform_serial_identifier=platform, burst_id=burst_id,
167:             absolute_burst_id=absolute, swath_identifier=swath,
168:             polarisation_channels=polarization, orbit_direction=direction,
169:             relative_orbit_number=relative,
170:             content_start=_parse_datetime(content_date.get("Start")),
171:             content_end=_parse_datetime(content_date.get("End")),
172:         )
173: 
174:     def model_dump(self) -> dict[str, Any]:
175:         return {
176:             "id": self.id, "name": self.name, "parent_product_name": self.parent_product_name,
177:             "platform_serial_identifier": self.platform_serial_identifier, "burst_id": self.burst_id,
178:             "absolute_burst_id": self.absolute_burst_id, "swath_identifier": self.swath_identifier,
179:             "polarisation_channels": self.polarisation_channels, "orbit_direction": self.orbit_direction,
180:             "relative_orbit_number": self.relative_orbit_number,
181:             "content_start": self.content_start.isoformat() if self.content_start else None,
182:             "content_end": self.content_end.isoformat() if self.content_end else None,
183:         }
184: 
185: 
186: def _parse_datetime(value: Any) -> datetime | None:
187:     if value is None:
188:         return None
189:     try:
190:         return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
191:     except ValueError:
192:         raise CdseProtocolError("CDSE burst record has invalid acquisition time",
193:                                 reason_code="CDSE_INVALID_BURST_METADATA", stage="CDSE_CATALOGUE") from None
```

## D15. CDSE не виконує заявлені межі тіла відповіді й deadline

### `src/insar_monitor/providers/cdse.py:236-252`
```text
236: def _response_json(response: httpx.Response, *, stage: str, max_bytes: int) -> dict[str, Any]:
237:     raw = response.content
238:     if len(raw) > max_bytes:
239:         raise CdseProtocolError("CDSE JSON response exceeds the configured limit",
240:                                 reason_code="CDSE_RESPONSE_TOO_LARGE", http_status=response.status_code,
241:                                 host=response.request.url.host, stage=stage)
242:     try:
243:         value = json.loads(raw.decode("utf-8"))
244:     except (UnicodeDecodeError, json.JSONDecodeError):
245:         raise CdseProtocolError("CDSE returned invalid JSON", reason_code="CDSE_INVALID_JSON",
246:                                 http_status=response.status_code, host=response.request.url.host,
247:                                 stage=stage) from None
248:     if not isinstance(value, dict):
249:         raise CdseProtocolError("CDSE returned a non-object JSON response",
250:                                 reason_code="CDSE_INVALID_JSON", http_status=response.status_code,
251:                                 host=response.request.url.host, stage=stage)
252:     return value
```

### `src/insar_monitor/providers/cdse.py:258-303`
```text
258:     def __init__(self, *, client: httpx.Client | None = None,
259:                  credentials: CdseCredentials | None = None,
260:                  settings: DownloadSettings | None = None,
261:                  max_response_bytes: int = 8 * 1024 * 1024,
262:                  max_redirects: int = 4):
263:         self.settings = settings or DownloadSettings()
264:         self.credentials = credentials or CdseCredentials.from_environment()
265:         self.max_response_bytes = max_response_bytes
266:         self.max_redirects = max_redirects
267:         self._owned = client is None
268:         timeout = httpx.Timeout(self.settings.read_timeout_s, connect=self.settings.connect_timeout_s)
269:         self.client = client or httpx.Client(follow_redirects=False, trust_env=True, timeout=timeout)
270:         self.request_count = 0
271: 
272:     def close(self) -> None:
273:         if self._owned:
274:             self.client.close()
275: 
276:     def __enter__(self) -> "CdseClient":
277:         return self
278: 
279:     def __exit__(self, *_exc) -> None:
280:         self.close()
281: 
282:     def _get_json(self, url: str, *, params: dict[str, Any] | None = None,
283:                   stage: str = "CDSE_CATALOGUE") -> dict[str, Any]:
284:         _validate_url(url)
285:         self.request_count += 1
286:         if self.request_count > self.settings.max_requests:
287:             raise CdseError("CDSE request budget exceeded", reason_code="CDSE_REQUEST_BUDGET",
288:                             host=urlsplit(url).hostname, stage=stage)
289:         response = self.client.get(url, params=params, follow_redirects=False)
290:         if response.status_code == 401:
291:             raise CdseAuthenticationError("CDSE catalogue authorization failed", reason_code="CDSE_AUTH_REQUIRED",
292:                                           http_status=401, host=response.request.url.host, stage=stage)
293:         if response.status_code == 404:
294:             raise CdseError("CDSE burst was not found", reason_code="CDSE_BURST_NOT_FOUND",
295:                             http_status=404, host=response.request.url.host, stage=stage)
296:         if response.status_code != 200:
297:             raise CdseError(f"CDSE catalogue returned HTTP {response.status_code}",
298:                             reason_code="CDSE_CATALOGUE_ERROR", http_status=response.status_code,
299:                             host=response.request.url.host, stage=stage)
300:         if _content_type(response) not in CDSE_JSON_CONTENT_TYPES:
301:             raise CdseProtocolError("CDSE catalogue response is not JSON", reason_code="CDSE_INVALID_CONTENT_TYPE",
302:                                     http_status=response.status_code, host=response.request.url.host, stage=stage)
303:         return _response_json(response, stage=stage, max_bytes=self.max_response_bytes)
```

### `src/insar_monitor/providers/cdse.py:378-410`
```text
378:     def access_token(self) -> str:
379:         """Exchange local username/password for a CDSE token in memory."""
380:         if self.credentials.token:
381:             return self.credentials.token
382:         if not (self.credentials.username and self.credentials.password):
383:             raise CdseAuthenticationError("CDSE credentials are not configured",
384:                                           reason_code="CDSE_AUTH_REQUIRED", host=urlsplit(CDSE_TOKEN_URL).hostname,
385:                                           stage="CDSE_TOKEN")
386:         self.request_count += 1
387:         if self.request_count > self.settings.max_requests:
388:             raise CdseError("CDSE request budget exceeded", reason_code="CDSE_REQUEST_BUDGET",
389:                             host=urlsplit(CDSE_TOKEN_URL).hostname, stage="CDSE_TOKEN")
390:         response = self.client.post(
391:             CDSE_TOKEN_URL,
392:             data={"client_id": CDSE_CLIENT_ID, "username": self.credentials.username,
393:                   "password": self.credentials.password, "grant_type": "password"},
394:             follow_redirects=False,
395:         )
396:         if response.status_code in {400, 401, 403}:
397:             raise CdseAuthenticationError("CDSE rejected the local credentials",
398:                                           reason_code="CDSE_INVALID_CREDENTIALS", http_status=response.status_code,
399:                                           host=response.request.url.host, stage="CDSE_TOKEN")
400:         if response.status_code != 200:
401:             raise CdseError(f"CDSE token endpoint returned HTTP {response.status_code}",
402:                             reason_code="CDSE_TOKEN_ERROR", http_status=response.status_code,
403:                             host=response.request.url.host, stage="CDSE_TOKEN")
404:         payload = _response_json(response, stage="CDSE_TOKEN", max_bytes=self.max_response_bytes)
405:         token = payload.get("access_token")
406:         if not isinstance(token, str) or not token:
407:             raise CdseProtocolError("CDSE token response has no access token",
408:                                     reason_code="CDSE_TOKEN_MISSING", http_status=200,
409:                                     host=response.request.url.host, stage="CDSE_TOKEN")
410:         return token
```

### `src/insar_monitor/providers/cdse.py:469-563`
```text
469:     def _download_authenticated_burst(self, burst_uuid: str, output: Path, token: str) -> dict[str, Any]:
470:         output = Path(output)
471:         if output.is_symlink():
472:             raise CdseError("CDSE output symlink is not allowed", reason_code="CDSE_OUTPUT_INVALID",
473:                             stage="CDSE_BURST")
474:         output = output.resolve()
475:         if output.exists():
476:             raise CdseError("CDSE output already exists; choose a new path",
477:                             reason_code="CDSE_OUTPUT_EXISTS", stage="CDSE_BURST")
478:         output.parent.mkdir(parents=True, exist_ok=True)
479:         temp = output.with_name(output.name + ".part")
480:         temp.unlink(missing_ok=True)
481:         current = f"{CDSE_BURSTS_URL}({burst_uuid})/$value"
482:         redirects = 0
483:         try:
484:             while True:
485:                 _validate_url(current)
486:                 self.request_count += 1
487:                 if self.request_count > self.settings.max_requests:
488:                     raise CdseError("CDSE request budget exceeded", reason_code="CDSE_REQUEST_BUDGET",
489:                                     host=urlsplit(current).hostname, stage="CDSE_BURST")
490:                 with self.client.stream(
491:                     "POST", current,
492:                     headers={"Authorization": f"Bearer {token}", "Accept": "application/zip"},
493:                     follow_redirects=False,
494:                 ) as response:
495:                     if response.status_code in {301, 302, 303, 307, 308}:
496:                         if redirects >= self.max_redirects:
497:                             raise CdseError("CDSE returned too many redirects", reason_code="CDSE_REDIRECT_LIMIT",
498:                                             host=response.request.url.host, stage="CDSE_BURST")
499:                         location = response.headers.get("location")
500:                         if not location:
501:                             raise CdseProtocolError("CDSE redirect has no Location header",
502:                                                     reason_code="CDSE_REDIRECT_INVALID", host=response.request.url.host,
503:                                                     stage="CDSE_BURST")
504:                         current = urljoin(current, location)
505:                         redirects += 1
506:                         continue
507:                     if response.status_code in {401, 403}:
508:                         raise CdseAuthenticationError("CDSE rejected the burst access token",
509:                                                       reason_code="CDSE_AUTH_REQUIRED", http_status=response.status_code,
510:                                                       host=response.request.url.host, stage="CDSE_BURST")
511:                     if response.status_code != 200:
512:                         raise CdseError(f"CDSE burst endpoint returned HTTP {response.status_code}",
513:                                         reason_code="CDSE_BURST_ERROR", http_status=response.status_code,
514:                                         host=response.request.url.host, stage="CDSE_BURST")
515:                     content_type = _content_type(response)
516:                     if content_type not in CDSE_ARCHIVE_CONTENT_TYPES:
517:                         raise CdseProtocolError("CDSE burst response is not a ZIP-compatible object",
518:                                                 reason_code="CDSE_INVALID_CONTENT_TYPE", http_status=200,
519:                                                 host=response.request.url.host, stage="CDSE_BURST")
520:                     declared = response.headers.get("content-length")
521:                     if declared is not None:
522:                         try:
523:                             declared_bytes = int(declared)
524:                         except ValueError:
525:                             raise CdseProtocolError("CDSE returned an invalid Content-Length",
526:                                                     reason_code="CDSE_INVALID_CONTENT_LENGTH", http_status=200,
527:                                                     host=response.request.url.host, stage="CDSE_BURST") from None
528:                         if declared_bytes < 0 or declared_bytes > self.settings.max_archive_bytes:
529:                             raise CdseError("CDSE burst exceeds the configured archive limit",
530:                                             reason_code="CDSE_ARCHIVE_TOO_LARGE", http_status=200,
531:                                             host=response.request.url.host, stage="CDSE_BURST")
532:                     digest = hashlib.sha256()
533:                     total = 0
534:                     first = b""
535:                     with temp.open("xb") as stream:
536:                         for block in response.iter_bytes(1024 * 1024):
537:                             if not block:
538:                                 continue
539:                             if not first:
540:                                 first = block[:4]
541:                             total += len(block)
542:                             if total > self.settings.max_archive_bytes or total > self.settings.max_transfer_bytes:
543:                                 raise CdseError("CDSE burst exceeded the configured byte limit",
544:                                                 reason_code="CDSE_ARCHIVE_TOO_LARGE", http_status=200,
545:                                                 host=response.request.url.host, stage="CDSE_BURST")
546:                             stream.write(block)
547:                             digest.update(block)
548:                     if first not in {b"PK\x03\x04", b"PK\x05\x06"}:
549:                         raise CdseProtocolError("CDSE response is not a ZIP archive",
550:                                                 reason_code="CDSE_NOT_ZIP", http_status=200,
551:                                                 host=response.request.url.host, stage="CDSE_BURST")
552:                     break
553:             # Same-volume rename is atomic and refuses an existing destination.
554:             os.rename(temp, output)
555:         finally:
556:             temp.unlink(missing_ok=True)
557:         return {
558:             "status": "CDSE_BURST_ARCHIVE_RECEIVED", "provider": "CDSE", "burst_id": burst_uuid,
559:             "path": str(output), "bytes": total, "sha256": digest.hexdigest(),
560:             "redirect_count": redirects, "request_count": self.request_count,
561:             "credential_mode": self.credentials.mode,
562:             "integrity_scope": "LOCAL_SHA256_AND_ZIP_MAGIC_NOT_PROVIDER_SIGNATURE",
563:         }
```

## D16. CDSE може перезаписати файл, який з’явився під час download

### `src/insar_monitor/providers/cdse.py:469-483`
```text
469:     def _download_authenticated_burst(self, burst_uuid: str, output: Path, token: str) -> dict[str, Any]:
470:         output = Path(output)
471:         if output.is_symlink():
472:             raise CdseError("CDSE output symlink is not allowed", reason_code="CDSE_OUTPUT_INVALID",
473:                             stage="CDSE_BURST")
474:         output = output.resolve()
475:         if output.exists():
476:             raise CdseError("CDSE output already exists; choose a new path",
477:                             reason_code="CDSE_OUTPUT_EXISTS", stage="CDSE_BURST")
478:         output.parent.mkdir(parents=True, exist_ok=True)
479:         temp = output.with_name(output.name + ".part")
480:         temp.unlink(missing_ok=True)
481:         current = f"{CDSE_BURSTS_URL}({burst_uuid})/$value"
482:         redirects = 0
483:         try:
```

### `src/insar_monitor/providers/cdse.py:527-563`
```text
527:                                                     host=response.request.url.host, stage="CDSE_BURST") from None
528:                         if declared_bytes < 0 or declared_bytes > self.settings.max_archive_bytes:
529:                             raise CdseError("CDSE burst exceeds the configured archive limit",
530:                                             reason_code="CDSE_ARCHIVE_TOO_LARGE", http_status=200,
531:                                             host=response.request.url.host, stage="CDSE_BURST")
532:                     digest = hashlib.sha256()
533:                     total = 0
534:                     first = b""
535:                     with temp.open("xb") as stream:
536:                         for block in response.iter_bytes(1024 * 1024):
537:                             if not block:
538:                                 continue
539:                             if not first:
540:                                 first = block[:4]
541:                             total += len(block)
542:                             if total > self.settings.max_archive_bytes or total > self.settings.max_transfer_bytes:
543:                                 raise CdseError("CDSE burst exceeded the configured byte limit",
544:                                                 reason_code="CDSE_ARCHIVE_TOO_LARGE", http_status=200,
545:                                                 host=response.request.url.host, stage="CDSE_BURST")
546:                             stream.write(block)
547:                             digest.update(block)
548:                     if first not in {b"PK\x03\x04", b"PK\x05\x06"}:
549:                         raise CdseProtocolError("CDSE response is not a ZIP archive",
550:                                                 reason_code="CDSE_NOT_ZIP", http_status=200,
551:                                                 host=response.request.url.host, stage="CDSE_BURST")
552:                     break
553:             # Same-volume rename is atomic and refuses an existing destination.
554:             os.rename(temp, output)
555:         finally:
556:             temp.unlink(missing_ok=True)
557:         return {
558:             "status": "CDSE_BURST_ARCHIVE_RECEIVED", "provider": "CDSE", "burst_id": burst_uuid,
559:             "path": str(output), "bytes": total, "sha256": digest.hexdigest(),
560:             "redirect_count": redirects, "request_count": self.request_count,
561:             "credential_mode": self.credentials.mode,
562:             "integrity_scope": "LOCAL_SHA256_AND_ZIP_MAGIC_NOT_PROVIDER_SIGNATURE",
563:         }
```

## D17. ASF max_requests і request_count не враховують retries

### `src/insar_monitor/http_source.py:41-88`
```text
41:     def _get(self, client, params, deadline, record):
42:         cfg = self.settings
43:         for attempt in range(cfg.retries + 1):
44:             remaining = deadline-time.monotonic()
45:             if remaining <= 0:
46:                 raise CatalogueUnavailable("Catalogue search deadline exceeded; no fallback data")
47:             try:
48:                 timeout = httpx.Timeout(min(cfg.read_timeout_s, remaining),
49:                                         connect=min(cfg.connect_timeout_s, remaining))
50:                 with client.stream("GET", ASF_SEARCH_URL, params=params, timeout=timeout) as response:
51:                     status = response.status_code
52:                     if status == 429 or status in {500, 502, 503, 504}:
53:                         if attempt == cfg.retries:
54:                             raise CatalogueUnavailable(f"ASF returned HTTP {status}; retry budget exhausted")
55:                         logger.warning("catalogue_retry", extra={"attempt": attempt+1,"status_code":status})
56:                         # Bound Retry-After; ignore untrusted or nonnumeric headers.
57:                         try: retry_after = min(10., max(0., float(response.headers.get("retry-after", 0))))
58:                         except ValueError: retry_after = 0.
59:                         delay = max(retry_after, cfg.retry_backoff_s * 2**attempt)
60:                     elif status != 200:
61:                         raise CatalogueUnavailable(f"ASF returned HTTP {status}; no substitute scenes returned")
62:                     else:
63:                         data = bytearray()
64:                         for chunk in response.iter_bytes():
65:                             data.extend(chunk)
66:                             if len(data) > cfg.max_response_bytes:
67:                                 raise CatalogueProtocolError("Catalogue response exceeds byte limit; narrow query")
68:                             if time.monotonic() > deadline:
69:                                 raise CatalogueUnavailable("Catalogue search deadline exceeded while receiving metadata")
70:                         body = bytes(data)
71:                         if record: record(params, body, status)
72:                         try: payload = json.loads(body)
73:                         except (ValueError, UnicodeError) as exc:
74:                             raise CatalogueProtocolError("ASF did not return JSON metadata") from exc
75:                         if not isinstance(payload, dict) or payload.get("type") != "FeatureCollection" or not isinstance(payload.get("features"), list):
76:                             raise CatalogueProtocolError("Expected ASF GeoJSON FeatureCollection, not an empty/error substitute")
77:                         if any(not isinstance(f, dict) or f.get("type") != "Feature" or not isinstance(f.get("properties"), dict) for f in payload["features"]):
78:                             raise CatalogueProtocolError("Malformed ASF feature")
79:                         return payload["features"]
80:             except httpx.TransportError as exc:
81:                 if attempt == cfg.retries:
82:                     raise CatalogueUnavailable(f"ASF connection failed ({type(exc).__name__}); no substitute scenes returned") from exc
83:                 delay = cfg.retry_backoff_s * 2**attempt
84:                 logger.warning("catalogue_retry", extra={"attempt":attempt+1,"error_type":type(exc).__name__})
85:             remaining = deadline-time.monotonic()
86:             if delay >= remaining:
87:                 raise CatalogueUnavailable("Catalogue retry would exceed deadline")
88:             time.sleep(delay)
```

### `src/insar_monitor/http_source.py:98-128`
```text
98:         windows = [(datetime.fromisoformat(params["start"]), datetime.fromisoformat(params["end"]),0)]
99:         unique: dict[str,dict] = {}
100:         complete, calls = True, 0
101:         try:
102:             while windows:
103:                 if calls >= cfg.max_requests:
104:                     complete = False
105:                     break
106:                 lo, hi, depth = windows.pop()
107:                 limit = min(cfg.page_size, max_products) + 1
108:                 p = {**params, "start":lo.isoformat(), "end":hi.isoformat(), "maxResults":limit,"output":"geojson"}
109:                 features = self._get(client, p, deadline, record)
110:                 calls += 1
111:                 if len(features) >= limit and depth < 25 and (hi-lo).total_seconds()>1:
112:                     midpoint = lo + (hi-lo)/2
113:                     windows.extend([(midpoint,hi,depth+1),(lo,midpoint,depth+1)])
114:                     continue  # capped parent window is not evidence of completeness
115:                 if len(features) >= limit:
116:                     complete = False
117:                 for f in features:
118:                     ident = f["properties"].get("fileID") or f["properties"].get("sceneName")
119:                     if not isinstance(ident,str) or not ident:
120:                         raise CatalogueProtocolError("Catalogue feature has no unique product identifier")
121:                     if ident in unique and unique[ident] != f:
122:                         raise CatalogueProtocolError("Conflicting metadata for the same product in one search")
123:                     unique[ident] = f
124:                     if len(unique)>max_products:
125:                         complete = False
126:                         break
127:                 if len(unique)>max_products: break
128:             return FetchResult(list(unique.values())[:max_products], complete, calls)
```

## D18. Метрика circular phase error використовує арифметичне середнє

### `src/insar_monitor/phase_diagnostics.py:32-74`
```text
32: def interferogram_algebra_diagnostics(reference, secondary, observed, flat_earth_phase_rad):
33:     """Compare reference*conj(secondary)*exp(-i*flatEarth), preserving input signs."""
34:     r, s, z = [np.asarray(value, dtype=np.complex128) for value in (reference, secondary, observed)]
35:     f = np.asarray(flat_earth_phase_rad, dtype=np.float64)
36:     if (r.ndim != 2 or r.size == 0 or r.size > 1_000_000
37:             or any(value.shape != r.shape for value in (s,z,f))):
38:         raise ValueError('Expected matching nonempty 2D arrays, at most one million samples')
39:     finite = np.isfinite(r) & np.isfinite(s) & np.isfinite(z) & np.isfinite(f)
40:     nonzero = (r != 0) & (s != 0) & (z != 0)
41:     valid = finite & nonzero
42:     if not np.any(valid):
43:         raise ValueError('No finite nonzero complex support for phase comparison')
44:     with np.errstate(over='ignore', invalid='ignore'):
45:         expected = r[valid] * np.conj(s[valid]) * np.exp(-1j * f[valid])
46:     if not np.all(np.isfinite(expected)) or np.any(expected == 0):
47:         raise ValueError('Complex arithmetic overflow or underflow; diagnostic is undefined')
48:     actual = z[valid]
49:     error = np.angle(np.exp(1j * (np.angle(actual) - np.angle(expected))))
50:     amplitude_error = np.abs(np.abs(actual) - np.abs(expected)) / np.abs(expected)
51:     if not np.all(np.isfinite(amplitude_error)):
52:         raise ValueError('Relative amplitude diagnostic overflow')
53:     return {
54:         'status': 'INTERFEROGRAM_ALGEBRA_DIAGNOSTIC_NOT_INSAR_READY',
55:         'scientific_validation': 'NOT_VALIDATED',
56:         'formula': 'reference * conjugate(secondary) * exp(-i * flat_earth_phase_rad)',
57:         'shape_lines_samples': list(r.shape), 'total_samples': int(r.size),
58:         'compared_finite_nonzero_samples': int(np.count_nonzero(valid)),
59:         'excluded_nonfinite_samples': int(np.count_nonzero(~finite)),
60:         'excluded_finite_zero_samples': int(np.count_nonzero(finite & ~nonzero)),
61:         'circular_phase_error_rad': {
62:             'mean_signed': float(np.mean(error)), 'rms': float(np.sqrt(np.mean(error**2))),
63:             'max_absolute': float(np.max(np.abs(error))),
64:             'p99_absolute': float(np.quantile(np.abs(error), .99)),
65:         },
66:         'relative_amplitude_error': {'max': float(np.max(amplitude_error)),
67:                                      'p99': float(np.quantile(amplitude_error,.99))},
68:         'limitations': [
69:             'This checks algebra using supplied co-registered arrays and supplied phase correction.',
70:             'No independent co-registration, parent-SLC phase preservation or physical displacement is validated.',
71:             'Zero and nonfinite inputs are excluded and counted, not assigned phase zero.',
72:             'No acceptance tolerance is invented; exported phase rounding contributes to residual differences.',
73:         ],
74:     }
```

## D19. Deburst mapping виключає останній stored row

### `src/insar_monitor/deburst_diagnostics.py:6-42`
```text
6: def deburst_row_candidates(burst_start_seconds, lines_per_burst, interval_seconds,
7:                            target_rows, *, target_start_seconds=0.0, timing_uncertainty_seconds=0.0):
8:     """Predict nearest stored rows; retain both seam candidates within declared timing uncertainty."""
9:     starts = list(burst_start_seconds)
10:     rows = list(target_rows)
11:     dt = interval_seconds
12:     uncertainty = timing_uncertainty_seconds
13:     if (not starts or len(starts) > 64 or type(lines_per_burst) is not int or lines_per_burst < 2
14:             or len(rows) > 100000 or any(type(y) is not int or y < 0 for y in rows)
15:             or rows != sorted(set(rows)) or not math.isfinite(dt) or dt <= 0
16:             or not math.isfinite(target_start_seconds) or not math.isfinite(uncertainty)
17:             or uncertainty < 0 or uncertainty >= dt / 2
18:             or any(not math.isfinite(v) for v in starts)
19:             or any(a >= b for a,b in zip(starts, starts[1:]))):
20:         raise ValueError('Invalid or unbounded deburst timing inputs')
21:     ends = [v + (lines_per_burst - 1) * dt for v in starts]
22:     mapping = []
23:     for y in rows:
24:         time = target_start_seconds + y * dt
25:         available = [j for j in range(len(starts)) if starts[j] <= time < ends[j]]
26:         if len(available) > 2:
27:             raise ValueError('More than two overlapping bursts are unsupported')
28:         ambiguous = False
29:         if len(available) == 2:
30:             left, right = available
31:             if right != left + 1:
32:                 raise ValueError('Nonadjacent overlap is unsupported')
33:             midpoint = (ends[left] + starts[right]) / 2
34:             ambiguous = uncertainty > 0 and abs(time - midpoint) <= uncertainty
35:             if not ambiguous:
36:                 available = [right if time > midpoint else left]
37:         indices = [j * lines_per_burst + math.floor((time - starts[j]) / dt + .5) for j in available]
38:         if any(index < j * lines_per_burst or index >= (j + 1) * lines_per_burst
39:                for index,j in zip(indices, available)):
40:             raise ValueError('Nearest row would leave burst bounds')
41:         mapping.append({'target_row': y, 'source_rows': indices, 'timing_ambiguous': ambiguous})
42:     return mapping
```

## D20. Zero-Doppler guess може залежати від часового поясу машини

### `scripts/check_calern_phase_reference_budget.py:17-23`
```text
17:     orbit.APEX=xyz;orbit.LAT=lat;orbit.LON=lon
18:     paths=[src,Path(orbit.__file__),Path(__file__)];looks=[]
19:     for date,guess,name in orbit.SCENES:
20:         p=B/'orbits'/name;paths.append(p)
21:         stamp,look=orbit.zero_doppler_state(orbit.parse_orbit(p),datetime.fromisoformat(guess).timestamp())
22:         assert abs(np.linalg.norm(look)-1)<1e-12
23:         looks.append(dict(date=date,zero_doppler_timestamp_utc=stamp,ground_to_satellite_enu=list(look)))
```

### `scripts/check_calern_height_geometry.py:32-39`
```text
32:     assert np.ptp(g[0])<1e-9 and np.ptp(g[-1])<1e-9 and np.max(abs(g[:,0]-g[:,-1]))<1e-9
33:     N=bilinear(g,(90-math.degrees(lat))/.25,(math.degrees(lon)%360)/.25);demh=H+N
34:     paths=[prior,dem,gp,Path(o.__file__),Path(__file__)];states=[]
35:     for date,guess,name in o.SCENES:
36:         p=B/'orbits'/name;paths.append(p);states.append((o.parse_orbit(p),datetime.fromisoformat(guess).timestamp()))
37:     o.LAT=lat;o.LON=lon
38:     def differential(height):
39:         o.APEX=ecef(lat,lon,height);ranges=[]
```

## D21. Runtime наукові перевірки написані через assert

### `scripts/check_calern_troposphere.py:1-30`
```text
1: """Observed GNSS zenith delays at SAR epochs; approximate LOS sensitivity only."""
2: from pathlib import Path
3: from datetime import datetime,timezone
4: import hashlib,json,zipfile,gzip
5: import numpy as np
6: R=Path(__file__).resolve().parents[1];D=R/'work/catmo14'
7: def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
8: def parse(text,doy):
9:     segment=text.split('+TROP/SOLUTION\n')[1].split('-TROP/SOLUTION')[0];rows=[]
10:     for line in segment.splitlines():
11:         if line.startswith('*') or not line.strip():continue
12:         v=line.split();assert v[0]=='GRAS' and len(v)==12
13:         y,day,seconds=map(int,v[1].split(':'));assert y==19 and day==doy
14:         rows.append([seconds,*map(float,v[2:])])
15:     a=np.array(rows);assert len(a)==288 and np.all(np.diff(a[:,0])==300)
16:     return a
17: def main():
18:     receipt=json.loads((D/'receipt.json').read_text());p=D/'GRAS.2019.trop.zip';assert sha(p)==receipt['sha256']
19:     budgetpath=R/'work/cbudget14/phase-reference-budget.json';budget=json.loads(budgetpath.read_text());results=[]
20:     with zipfile.ZipFile(p) as z:
21:         for doy,look in zip((222,234),budget['look_vectors']):
22:             name=f'GRAS.2019.{doy:03d}.trop.gz';data=gzip.decompress(z.read(name));assert len(data)<1000000
23:             retained=D/name[:-3];assert retained.read_bytes()==data
24:             a=parse(data.decode(),doy);stamp=look['zero_doppler_timestamp_utc'];t=datetime.fromtimestamp(stamp,timezone.utc)
25:             seconds=t.hour*3600+t.minute*60+t.second+t.microsecond/1e6;scenarios=[]
26:             for offset in (0,18):
27:                 s=seconds+offset;j=int(np.searchsorted(a[:,0],s));assert 0<j<len(a)
28:                 lo,hi=a[j-1],a[j];w=(s-lo[0])/(hi[0]-lo[0]);value=lo*(1-w)+hi*w
29:                 # Do not assume unreported covariance between neighboring estimates.
30:                 scenarios.append(dict(assumed_label_offset_from_utc_seconds=offset,query_seconds_of_day=s,bracket_seconds=[lo[0],hi[0]],
```

### `scripts/check_calern_gnss_reference.py:1-33`
```text
1: """Prepare external GRAS daily displacement; not SAR phase validation."""
2: from pathlib import Path
3: import json,hashlib
4: import numpy as np
5: R=Path(__file__).resolve().parents[1];D=R/'work/cphase14'
6: def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
7: def main():
8:     receipt=json.loads((D/'gnss-source-receipt.json').read_text())
9:     for item in receipt:
10:         p=D/item['url'].rsplit('/',1)[1];assert sha(p)==item['sha256']
11:     lines=(D/'GRAS.tenv3').read_text().splitlines();rows=[]
12:     for date in ('19AUG10','19AUG22'):
13:         found=[s.split() for s in lines[1:] if s.split()[1]==date];assert len(found)==1
14:         v=found[0];assert v[0]=='GRAS' and len(v)==23
15:         position=np.array([float(v[7])+float(v[8]),float(v[9])+float(v[10]),float(v[11])+float(v[12])])
16:         sigma=np.array([float(v[i]) for i in (14,15,16)])
17:         correlation=np.eye(3)
18:         for (i,j),k in zip(((0,1),(0,2),(1,2)),(17,18,19)):correlation[i,j]=correlation[j,i]=float(v[k])
19:         covariance=correlation*np.outer(sigma,sigma);assert np.linalg.eigvalsh(covariance).min()>0
20:         rows.append(dict(date=date,position_enu_graticule_m=position.tolist(),covariance_m2=covariance.tolist(),antenna_height_m=float(v[13]),source_row=' '.join(v)))
21:     assert rows[0]['antenna_height_m']==rows[1]['antenna_height_m']
22:     delta=np.array(rows[1]['position_enu_graticule_m'])-rows[0]['position_enu_graticule_m']
23:     cov=sum(np.array(v['covariance_m2']) for v in rows)
24:     result=dict(status='EXTERNAL_DAILY_GNSS_REFERENCE_ACQUIRED_NOT_SAR_VALIDATION',scientific_readiness='NOT_VALIDATED',station='GRAS',frame='IGS20',rows=rows,
25:         delta_secondary_minus_reference_enu_m=delta.tolist(),delta_covariance_zero_cross_epoch_assumption_m2=cov.tolist(),
26:         formal_sigma_enu_m_zero_cross_epoch_assumption=np.sqrt(np.diag(cov)).tolist(),
27:         input_sha256={str(D/name):sha(D/name) for name in ('GRAS.tenv3','README_tenv3.txt','gnss-source-receipt.json')},script_sha256=sha(Path(__file__)),
28:         limitations=['Daily GNSS estimates are not acquisition-instant observations. Cross-epoch covariance unavailable; summed covariance is an assumption, not total accuracy.',
29:         'GNSS monument GRAS is not reflector GRCC; local tie stability and epoch-specific motion transfer require verification.',
30:         'No comparison against SAR has been made. Need valid geolocated scatterer, LOS projection from retained orbit, consistent reference and phase sign, differential geometry/topography/atmosphere and phase ambiguity treatment.',
31:         'No phase-to-mm accuracy or physical acceptance is inferred from this reference preparation.'])
32:     (D/'external-gnss-reference.json').write_text(json.dumps(result,indent=2),encoding='utf-8');print(json.dumps(result))
33: if __name__=='__main__':main()
```

### `scripts/check_calern_phase_reference_budget.py:1-30`
```text
1: """External LOS reference budget and corrected target phase sensitivity, no residual claim."""
2: from pathlib import Path
3: from datetime import datetime
4: import sys,json,hashlib,math
5: import numpy as np
6: import check_calern_complex_phase as phase
7: R=Path(__file__).resolve().parents[1];B=R/'work/paris-validation/calern-metadata-search'
8: sys.path.insert(0,str(B))
9: import derive_calern_reflector_orientation as orbit
10: def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
11: def main():
12:     src=R/'work/cphase14/external-gnss-reference.json';g=json.loads(src.read_text())
13:     for p,h in g['input_sha256'].items():assert sha(Path(p))==h
14:     raw=g['rows'][0]['source_row'].split();lat=math.radians(float(raw[20]));lon=math.radians(float(raw[21]));h=float(raw[22])
15:     a=6378137.;e2=6.6943799901413165e-3;n=a/math.sqrt(1-e2*math.sin(lat)**2)
16:     xyz=((n+h)*math.cos(lat)*math.cos(lon),(n+h)*math.cos(lat)*math.sin(lon),(n*(1-e2)+h)*math.sin(lat))
17:     orbit.APEX=xyz;orbit.LAT=lat;orbit.LON=lon
18:     paths=[src,Path(orbit.__file__),Path(__file__)];looks=[]
19:     for date,guess,name in orbit.SCENES:
20:         p=B/'orbits'/name;paths.append(p)
21:         stamp,look=orbit.zero_doppler_state(orbit.parse_orbit(p),datetime.fromisoformat(guess).timestamp())
22:         assert abs(np.linalg.norm(look)-1)<1e-12
23:         looks.append(dict(date=date,zero_doppler_timestamp_utc=stamp,ground_to_satellite_enu=list(look)))
24:     # Fixed secondary-date LOS basis: avoids projecting absolute ENU coordinate offsets.
25:     u=np.array(looks[1]['ground_to_satellite_enu']);delta=np.array(g['delta_secondary_minus_reference_enu_m'])
26:     cov=np.array(g['delta_covariance_zero_cross_epoch_assumption_m2']);los=float(u@delta);sigma=float(np.sqrt(u@cov@u))
27:     freq=5405000454.33435;wave=299792458/freq
28:     folder=R/'work/cf14/corrected-ifg.data';bands=[]
29:     for ch in ('i','q'):
30:         ar,pp=phase.load(folder,f'{ch}_ifg_IW1_VV_10Aug2019_22Aug2019');bands.append(ar);paths+=pp
```

## D22. Parent sample comparator не вимагає комплексного SLC layout

### `scripts/compare_parent_slc_bursts.py:502-555`
```text
502: def parse_tiff_prefix(prefix, diagnostics: dict[str, Any] | None = None):
503:     try:
504:         with tifffile.TiffFile(prefix if isinstance(prefix, MetadataWindow) else BytesIO(prefix)) as tif:
505:             page = tif.pages[0]
506:             return {
507:                 "shape": tuple(page.shape),
508:                 "dtype": str(page.dtype),
509:                 "byteorder": tif.byteorder,
510:                 "compression": int(page.compression),
511:                 "rows_per_strip": int(page.rowsperstrip),
512:                 "dataoffsets": tuple(map(int, page.dataoffsets)),
513:                 "databytecounts": tuple(map(int, page.databytecounts)),
514:                 "bits_per_sample": int(page.bitspersample),
515:                 "samples_per_pixel": int(page.samplesperpixel),
516:             }
517:     except Exception as exc:
518:         if diagnostics is not None:
519:             # Only local parser errors, never remote URLs or credentials.
520:             diagnostics["parser_error_type"] = type(exc).__name__
521:             diagnostics["parser_error"] = str(exc)[:300]
522:         return None
523: 
524: 
525: def validate_raster_layout(meta: dict[str, Any], lines: int, samples: int, label: str) -> int:
526:     if meta["shape"] != (lines, samples):
527:         raise CompareError(f"{label} shape {meta['shape']} disagrees with annotation {(lines, samples)}.")
528:     if meta["compression"] != int(tifffile.COMPRESSION.NONE):
529:         raise CompareError(f"{label} TIFF has internal compression; refusing unplanned decoding.")
530:     if meta["rows_per_strip"] != 1 or len(meta["dataoffsets"]) != lines:
531:         raise CompareError(f"{label} TIFF does not have one independently addressed strip per row.")
532:     row_bytes = samples * 4  # two signed 16-bit I/Q components per complex sample
533:     if len(meta["databytecounts"]) != lines or any(count != row_bytes for count in meta["databytecounts"]):
534:         raise CompareError(f"{label} TIFF strip sizes do not match packed complex-int16 I/Q rows.")
535:     offsets = meta["dataoffsets"]
536:     if any(right != left + row_bytes for left, right in zip(offsets, offsets[1:])):
537:         raise CompareError(f"{label} TIFF pixel rows are not contiguous in the member stream.")
538:     return row_bytes
539: 
540: 
541: def source_metadata(path: Path, lines: int, samples: int) -> tuple[dict[str, Any], int]:
542:     with tifffile.TiffFile(path) as tif:
543:         page = tif.pages[0]
544:         meta = {
545:             "shape": tuple(page.shape),
546:             "dtype": str(page.dtype),
547:             "byteorder": tif.byteorder,
548:             "compression": int(page.compression),
549:             "rows_per_strip": int(page.rowsperstrip),
550:             "dataoffsets": tuple(map(int, page.dataoffsets)),
551:             "databytecounts": tuple(map(int, page.databytecounts)),
552:             "bits_per_sample": int(page.bitspersample),
553:             "samples_per_pixel": int(page.samplesperpixel),
554:         }
555:     return meta, validate_raster_layout(meta, lines, samples, f"Source {path.name}")
```

### `scripts/compare_parent_slc_bursts.py:900-964`
```text
900:     for burst in bursts.values():
901:         by_parent.setdefault(burst["parent_granule_id"], []).append(burst)
902: 
903:     for parent_id, selected in by_parent.items():
904:         product = expected_products[parent_id]
905:         url = product["url"]
906:         parsed = urlparse(url)
907:         if parsed.scheme != "https" or parsed.hostname != "datapool.asf.alaska.edu":
908:             raise CompareError("Unsafe or non-ASF parent ZIP URL in range probe.")
909:         session.current_category = "metadata"
910:         with RemoteZip(url, session=session, initial_buffer_size=64 * 1024) as archive:
911:             if archive.size() != product["catalogue_archive_size_bytes"]:
912:                 raise CompareError(f"Parent ZIP length changed for {parent_id}.")
913:             expected_member = product["selected_measurement_member"]
914:             member = archive.getinfo(expected_member["name"])
915:             if member.compress_type != zipfile.ZIP_DEFLATED:
916:                 raise CompareError(f"Parent measurement member is no longer ZIP_DEFLATED for {parent_id}.")
917:             if member.compress_size != expected_member["compressed_size_bytes"]:
918:                 raise CompareError(f"Parent measurement member size changed for {parent_id}.")
919:             annotation_candidates = [
920:                 name for name in product["annotation_member_names"]
921:                 if "iw2-slc-vv" in name.lower()
922:             ]
923:             if len(annotation_candidates) != 1:
924:                 raise CompareError(f"Expected one parent IW2/VV annotation member for {parent_id}.")
925:             annotation_info = archive.getinfo(annotation_candidates[0])
926:             annotation = inflate_member(session, url, archive.size(), annotation_info,
927:                                         "metadata", MAX_METADATA_BYTES)
928:             lines, samples, burst_count, _ = xml_values(annotation)
929:             prepared_targets = []
930:             open_sources = []
931:             try:
932:                 for burst in sorted(selected, key=lambda b: b["burst_index"]):
933:                     if burst["burst_index"] >= burst_count:
934:                         raise CompareError(f"Burst index {burst['burst_index']} is outside the parent annotation list.")
935:                     source_path = Path(burst["path"])
936:                     source_meta, row_bytes = source_metadata(source_path, lines, samples)
937:                     if int(np.prod(source_meta["shape"], dtype=np.int64)) * 4 != burst["provider_pixel_payload_bytes"]:
938:                         raise CompareError(f"Local source dimensions disagree with ASF payload bytes: {burst['file_name']}.")
939:                     source_file = source_path.open("rb")
940:                     open_sources.append(source_file)
941:                     prepared_targets.append({
942:                         **burst,
943:                         "lines": lines,
944:                         "samples": samples,
945:                         "row_bytes": row_bytes,
946:                         "source_meta": source_meta,
947:                         "source_stream": source_file,
948:                         "source_byteorder": source_meta["byteorder"],
949:                         "expected_parent_shape": (lines * burst_count, samples),
950:                     })
951:                 progress = {"parent_granule_id": parent_id}
952:                 session.current_category = "measurement"
953:                 product_result = stream_and_compare(
954:                     session, url, archive.size(), member, prepared_targets,
955:                     total_compressed_cap, progress, save_partial
956:                 )
957:                 product_result["parent_granule_id"] = parent_id
958:                 product_result["progress"] = progress
959:                 products.append(product_result)
960:                 save_partial(None)
961:                 print(
962:                     f"Compared {parent_id}: {progress['compressed_bytes_read']} compressed bytes read; "
963:                     f"{sum(b['complex_samples_compared'] for b in product_result['bursts'])} complex samples checked.",
964:                     flush=True,
```

## D23. Оголошені dependencies і тестовий статус не узгоджені з кодом

### `pyproject.toml:1-36`
```text
1: [build-system]
2: requires = ["setuptools>=68"]
3: build-backend = "setuptools.build_meta"
4: 
5: [project]
6: name = "insar-monitor"
7: version = "0.3.0"
8: description = "Sentinel-1 catalogue, stack screening and bounded single-burst SAFE ingestion"
9: readme = "README.md"
10: requires-python = ">=3.11"
11: dependencies = [
12:   "fastapi==0.128.2", "pydantic==2.13.4", "numpy==2.3.5",
13:   "httpx==0.28.1", "shapely==2.1.2", "pyproj==3.7.2",
14:   "uvicorn==0.48.0"
15: ]
16: 
17: [project.optional-dependencies]
18: io = ["tifffile==2026.5.15", "defusedxml==0.7.1"]
19: geodesy = ["scipy==1.17.0"]
20: test = ["pytest==9.0.2", "httpx==0.28.1"]
21: browser = ["playwright==1.63.0"]
22: snap-bridge = ["JPype1==1.6.0"]
23: 
24: [project.scripts]
25: insar-monitor = "insar_monitor.cli:main"
26: 
27: [tool.setuptools.packages.find]
28: where = ["src"]
29: 
30: [tool.pytest.ini_options]
31: pythonpath = ["src"]
32: testpaths = ["tests"]
33: markers = ["live: public ASF catalogue integration; opt-in and internet required"]
34: 
35: [tool.setuptools.package-data]
36: insar_monitor = ["web/*.html", "web/*.css", "web/*.js"]
```

### `tests/test_safe_validation_m02.py:320-335`
```text
320:     with pytest.raises(IntegrityError,match='size mismatch'):validate_safe(write_safe(tmp_path,files),scene(),settings=cfg())
321: 
322: 
323: def test_manifest_external_reference_never_fetched(tmp_path):
324:     files=safe_files();files['manifest.safe']=files['manifest.safe'].replace(b'./measurement/synthetic.tiff',b'https://evil.example/x')
325:     with pytest.raises(IntegrityError,match='External'):validate_safe(write_safe(tmp_path,files),scene(),settings=cfg())
326: 
327: 
328: def test_manifest_repeated_current_directory_prefix_is_normalized(tmp_path):
329:     files=safe_files();files['manifest.safe']=files['manifest.safe'].replace(
330:         b'./measurement/synthetic.tiff',b'././measurement/synthetic.tiff')
331:     assert validate_safe(write_safe(tmp_path,files),scene(),settings=cfg())['status']=='SAFE_VALIDATED'
332: 
333: 
334: @pytest.mark.parametrize('old,new,match',[
335:  (b'<productType>SLC</productType>',b'<productType>GRD</productType>','Not IW SLC'),
```

### `.github/workflows/p04-validation.yml:1-62`
```text
1: name: P0.4 environment validation
2: 
3: on:
4:   push:
5:   pull_request:
6:   workflow_dispatch:
7: 
8: permissions:
9:   contents: read
10: 
11: jobs:
12:   python-and-browser:
13:     name: Python + browser / ${{ matrix.os }}
14:     runs-on: ${{ matrix.os }}
15:     timeout-minutes: 40
16:     strategy:
17:       fail-fast: false
18:       matrix:
19:         os: [ubuntu-latest, windows-latest, macos-latest]
20:         python-version: ['3.12']
21:     steps:
22:       - name: Check out source
23:         uses: actions/checkout@v7.0.1
24: 
25:       - name: Set up Python
26:         uses: actions/setup-python@v7.0.0
27:         with:
28:           python-version: ${{ matrix.python-version }}
29: 
30:       - name: Install development dependencies
31:         run: python -m pip install -r requirements-dev.txt
32: 
33:       - name: Check dependency consistency
34:         run: python -m pip check
35: 
36:       - name: Check repository
37:         run: python scripts/check_project.py --report work/project-check.json
38: 
39:       - name: Run test suite
40:         run: python -m pytest -q
41: 
42:       - name: Install Chromium system dependencies
43:         if: runner.os == 'Linux'
44:         run: python -m playwright install --with-deps chromium
45: 
46:       - name: Install Chromium
47:         if: runner.os != 'Linux'
48:         run: python -m playwright install chromium
49: 
50:       - name: Run local browser smoke test
51:         run: python scripts/browser_smoke.py --output-dir work/browser-smoke-ci
52: 
53:   docker-build:
54:     name: Build metadata API image
55:     runs-on: ubuntu-latest
56:     timeout-minutes: 30
57:     steps:
58:       - name: Check out source
59:         uses: actions/checkout@v7.0.1
60: 
61:       - name: Build local metadata API image
62:         run: docker build -f deploy/Dockerfile -t insar-monitor:p04-ci .
```

## D24. Два критичні runtime модулі не охоплені стандартною suite

### `src/insar_monitor/processing/preprocessing.py:1-40`
```text
1: """Fail-closed validation and reproducible manifesting for P1.2 SAR inputs.
2: 
3: This module does not process SLC/DEM pixels or execute a SAR engine. It validates
4: declared inputs, verifies their local bytes, selects a master from caller-supplied
5: measured criteria, and returns a deterministic preparation manifest.
6: """
7: from __future__ import annotations
8: 
9: import hashlib
10: import json
11: import math
12: import re
13: from datetime import datetime, timezone
14: from pathlib import Path, PureWindowsPath
15: from typing import Any, Literal
16: 
17: from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
18: 
19: 
20: IMPLEMENTED = True
21: TODO_ID = "P1.2"
22: SCHEMA_VERSION = "1.0"
23: _SHA256 = re.compile(r"^[0-9a-f]{64}$")
24: 
25: 
26: class PreparationIssue(BaseModel):
27:     """Stable machine-readable validation failure."""
28: 
29:     model_config = ConfigDict(extra="forbid")
30:     code: str
31:     path: str
32:     message: str
33: 
34: 
35: class PreparationError(ValueError):
36:     """Input rejected with one or more stable reason codes."""
37: 
38:     def __init__(self, issues: list[PreparationIssue]):
39:         self.issues = issues
40:         super().__init__("; ".join(f"{i.code} at {i.path}: {i.message}" for i in issues))
```

### `src/insar_monitor/pair_review.py:1-45`
```text
1: """Offline review of explicit SAR-only candidates, never a displacement processor."""
2: from __future__ import annotations
3: 
4: import csv
5: from datetime import date
6: import hashlib
7: from html import escape
8: import io
9: import json
10: import math
11: import re
12: from pathlib import Path, PurePosixPath
13: 
14: 
15: def _number(value: object) -> float:
16:     if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value):
17:         raise ValueError("LOS values must be finite numbers")
18:     return float(value)
19: 
20: 
21: def _day(value: str) -> str:
22:     if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
23:         raise ValueError("Epochs must use YYYY-MM-DD")
24:     return value
25: 
26: 
27: def _digest(path: Path) -> str:
28:     with path.open("rb") as stream:
29:         return hashlib.file_digest(stream, "sha256").hexdigest()
30: 
31: 
32: def _load_pair_result(path: Path) -> tuple[dict, list[tuple[str, Path]]]:
33:     """Check the review contract, candidate arithmetic, coverage, and attached hashes."""
34:     path = Path(path)
35:     if path.stat().st_size > 8_000_000:
36:         raise ValueError("Pair review input exceeds 8 MB")
37:     doc = json.loads(path.read_text(encoding="utf-8"))
38:     if not isinstance(doc, dict) or doc.get("schema_version") != 1:
39:         raise ValueError("Unsupported pair review schema")
40:     if doc.get("scientific_status") != "NOT_VALIDATED" or doc.get("physical_validation_complete") is not False:
41:         raise ValueError("This diagnostic importer cannot accept or promote scientific validation")
42:     if doc.get("GNSS_displacement_used_for_selection") is not False:
43:         raise ValueError("Candidate selection must explicitly exclude GNSS displacement")
44:     pair = doc["pair"]
45:     if (pair["units"] != "mm" or pair["contrast"] != "target_minus_reference"
```

## D25. Малі обмежені масиви все ще дозволяють надто дорогий brute-force search

### `src/insar_monitor/amplitude_diagnostics.py:16-49`
```text
16:     a, b = np.asarray(template, dtype=float), np.asarray(search, dtype=float)
17:     am, bm = np.asarray(template_valid), np.asarray(search_valid)
18:     if (a.ndim != 2 or b.ndim != 2 or am.shape != a.shape or bm.shape != b.shape
19:             or am.dtype != bool or bm.dtype != bool or a.size == 0
20:             or a.size > 65536 or b.size > 262144
21:             or any(n % 2 != 1 for n in (*a.shape, *b.shape))
22:             or any(x > y for x, y in zip(a.shape, b.shape))):
23:         raise ValueError("Expected bounded odd 2D windows and explicit boolean support")
24:     if not am.all() or not np.isfinite(a).all():
25:         return {"status": "INVALID_REFERENCE_SUPPORT", "eligible_candidates": 0}
26:     amplitude_scale = float(np.max(np.abs(a)))
27:     scaled = a / amplitude_scale if amplitude_scale else a
28:     centred = scaled - scaled.mean()
29:     norm = float(np.linalg.norm(centred))
30:     if norm == 0:
31:         return {"status": "FLAT_REFERENCE", "eligible_candidates": 0}
32:     margins = [(y - x) // 2 for x, y in zip(a.shape, b.shape)]
33:     candidates = []
34:     predicted = None
35:     for r in range(2*margins[0] + 1):
36:         for c in range(2*margins[1] + 1):
37:             window = b[r:r+a.shape[0], c:c+a.shape[1]]
38:             valid = bm[r:r+a.shape[0], c:c+a.shape[1]]
39:             if not valid.all() or not np.isfinite(window).all():
40:                 continue
41:             amplitude_scale = float(np.max(np.abs(window)))
42:             scaled = window / amplitude_scale if amplitude_scale else window
43:             removed = scaled - scaled.mean()
44:             scale = float(np.linalg.norm(removed))
45:             if scale == 0:
46:                 continue
47:             score = float(np.clip(np.sum(centred * removed) / (norm * scale), -1, 1))
48:             dr, dc = r - margins[0], c - margins[1]
49:             candidates.append((score, dr, dc))
```

## D26. PowerShell wrapper змінює cwd після перевірки відносних input paths

### `scripts/validate_multiburst_pair_windows.ps1:24-55`
```text
24: }
25: if (-not $PythonPath -or -not (Test-Path -LiteralPath $PythonPath -PathType Leaf)) {
26:     throw 'Project Python was not found. Supply -PythonPath with the environment Python executable.'
27: }
28: foreach ($inputPath in @($ReferenceSafe, $SecondarySafe, $Plan)) {
29:     if (-not (Test-Path -LiteralPath $inputPath)) {
30:         throw "Required input does not exist: $inputPath"
31:     }
32: }
33: $outputPath = [System.IO.Path]::GetFullPath($Output)
34: if (Test-Path -LiteralPath $outputPath) {
35:     throw "Refusing to overwrite an existing report: $outputPath"
36: }
37: $outputParent = Split-Path -Parent $outputPath
38: if (-not (Test-Path -LiteralPath $outputParent -PathType Container)) {
39:     throw "Report folder does not exist: $outputParent"
40: }
41: 
42: $pythonPath = (Resolve-Path -LiteralPath $PythonPath).Path
43: $oldPythonPath = $env:PYTHONPATH
44: Push-Location -LiteralPath $projectRoot
45: try {
46:     # The p04 virtual environment may be shared with the sibling checkout.
47:     # Prioritize this checkout's source tree for this process only.
48:     $env:PYTHONPATH = $sourceDirectory
49:     & $pythonPath -m insar_monitor.cli validate-multiburst-pair `
50:         $ReferenceSafe $SecondarySafe $Plan `
51:         --stack $Stack `
52:         --reference-epoch $ReferenceEpoch `
53:         --secondary-epoch $SecondaryEpoch `
54:         --output $outputPath
55:     if ($LASTEXITCODE -ne 0) {
```

## D27. Зведення містить hardcoded test count без зв’язку з новим запуском

### `scripts/summarize_amplitude_correspondence.py:28-37`
```text
28:     summary[label]["maximum_integer_residual_rows_columns"] = [max(abs(r[k]) for r in rows) for k in ("best_residual_rows", "best_residual_columns")]
29:     summary[label]["zero_residual_peak_count"] = sum((r["best_residual_rows"], r["best_residual_columns"]) == (0, 0) for r in rows)
30:     if data["within_epoch_amplitude_overlap"]:
31:         summary[label]["within_epoch_searches"] = {}
32:         for side in ("reference", "secondary"):
33:             selected = [r for r in data["within_epoch_amplitude_overlap"] if r["epoch"] == side and "best_ncc" in r]
34:             summary[label]["within_epoch_searches"][side] = {"windows": len(selected), "zero_residual_peaks": sum((r["best_residual_rows"], r["best_residual_columns"]) == (0, 0) for r in selected), "maximum_absolute_residual_rows_columns": [max(abs(r[k]) for r in selected) for k in ("best_residual_rows", "best_residual_columns")]}
35:     evidence[name] = file_sha256(path)
36: atomic_json(repo / "work/p11-observed-amplitude-summary-final-20261011.json", {"status": "SPARSE_OBSERVED_AMPLITUDE_DIAGNOSTICS_NOT_SCIENTIFIC_ACCEPTANCE", "scientific_readiness": "NOT_VALIDATED", "checks": summary, "evidence_sha256": evidence, "tests": {"passed": 31, "scope": "amplitude, phase algebra and raster support tests; workspace-local pytest temp directories"}, "limitations": ["No independent geolocation accuracy or subpixel TOPS phase criterion is accepted.", "Window counts are diagnostic and overlapping; they are not an AOI coverage fraction.", "Within-epoch cross-burst matches are weaker and have varying residuals; continuity and phase gates remain open.", "Early nonzero-only amplitude reports are preserved but superseded by the final annotation-mask reports listed here."]})
37: print(json.dumps(summary))
```

## D28. Асинхронний UI не прив’язує subset response до поточного search

### `src/insar_monitor/web/app.js:1-74`
```text
1: "use strict";
2: const byId = id => document.getElementById(id);
3: let discovery = null;
4: let subsetPlan = null;
5: function message(text, error = false) { byId("message").textContent = text; byId("message").classList.toggle("error", error); }
6: function make(tag, text, className) { const el = document.createElement(tag); if (text !== undefined) el.textContent = text; if (className) el.className = className; return el; }
7: function polygons(value) {
8:   if (value.type === "Feature") return polygons(value.geometry);
9:   if (value.type === "FeatureCollection") return value.features.flatMap(polygons);
10:   if (value.type === "Polygon") return [value.coordinates];
11:   if (value.type === "MultiPolygon") return value.coordinates;
12:   throw new Error("AOI має бути Polygon, MultiPolygon або FeatureCollection.");
13: }
14: function preview() {
15:   const rings = polygons(JSON.parse(byId("aoi").value));
16:   const points = rings.flat(2);
17:   if (!points.length || points.length > 20000 || points.some(p => p.length !== 2 || !p.every(Number.isFinite))) throw new Error("Некоректні координати AOI.");
18:   const xs = points.map(p => p[0]), ys = points.map(p => p[1]);
19:   const left = Math.min(...xs), right = Math.max(...xs), bottom = Math.min(...ys), top = Math.max(...ys);
20:   const width = right-left, height = top-bottom;
21:   if (!(width > 0 && height > 0)) throw new Error("AOI має мати ненульову площу.");
22:   const k = Math.min(640/width, 170/height);
23:   const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
24:   path.setAttribute("d", rings.flatMap(p => p.map(r => r.map((point, i) => `${i ? "L" : "M"}${30+(point[0]-left)*k},${195-(point[1]-bottom)*k}`).join(" ")+" Z")).join(" "));
25:   byId("preview").replaceChildren(path);
26: }
27: function save(value, name) { const blob = new Blob([JSON.stringify(value, null, 2)], {type:"application/json"}); const url=URL.createObjectURL(blob); const a=make("a"); a.href=url;a.download=name;a.click();setTimeout(() => URL.revokeObjectURL(url), 1000); }
28: async function post(path, body) {
29:   const response = await fetch(path, {method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
30:   const result=await response.json();
31:   if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : JSON.stringify(result.detail));
32:   return result;
33: }
34: byId("use-bbox").addEventListener("click", () => { try {
35:   const [w,s,e,n] = ["west","south","east","north"].map(id => Number(byId(id).value));
36:   if (![w,s,e,n].every(Number.isFinite) || w >= e || s >= n) throw new Error("Перевір межі прямокутника.");
37:   byId("aoi").value=JSON.stringify({type:"Polygon",coordinates:[[[w,s],[e,s],[e,n],[w,n],[w,s]]]},null,2); preview();
38: } catch(error) {message(error.message,true);} });
39: byId("preview-button").addEventListener("click", () => {try {preview();}catch(error){message(error.message,true);}});
40: byId("geojson-file").addEventListener("change", async event => { try {
41:   const file=event.target.files[0];if(!file)return;if(file.size>1000000)throw new Error("GeoJSON перевищує 1 MB. Спрости AOI.");
42:   byId("aoi").value=await file.text();preview();
43: } catch(error){message(error.message,true);} });
44: function render(result) {
45:   byId("results").hidden=false;
46:   byId("summary").textContent=`Сцен: ${result.products.length}. Статус: ${result.selection_status}. Відсутні напрями: ${result.missing_directions.join(", ") || "немає"}.`;
47:   const stacks=byId("stacks");stacks.replaceChildren();
48:   result.stacks.forEach(s => {const el=make("div",undefined,`stack${s.selected ? " selected" : ""}`);
49:     el.append(make("strong",`${s.selected ? "Обрано: " : "Кандидат: "}${s.direction} / Relative orbit ${s.relative_orbit}`));
50:     el.append(make("p",`Повних acquisitions: ${s.complete_acquisition_count} із ${s.acquisition_count}. Максимальний проміжок: ${s.max_gap_days === null ? "невідомий" : s.max_gap_days.toFixed(2)+" днів"}.`));
51:     el.append(make("p",s.selected ? s.selection_reason : s.rejection_reasons.join("; ")));stacks.append(el);});
52:   const tbody=byId("scenes");tbody.replaceChildren();
53:   result.products.forEach(p => {const tr=make("tr");
54:     [p.acquired_at,p.platform,p.direction,p.relative_orbit,`${p.available_polarizations.join(" + ")} → ${p.polarization}`,p.product_type,
55:      p.target_coverage_fraction === null ? "невідоме" : (p.target_coverage_fraction*100).toFixed(2)+"%",p.availability].forEach(value=>tr.append(make("td",String(value))));
56:     const cell=make("td"),details=make("details");details.append(make("summary","GeoJSON"),make("pre",JSON.stringify(p.footprint,null,2)));cell.append(details);tr.append(cell);tbody.append(tr);});
57:   byId("warnings").textContent=JSON.stringify({warnings:result.warnings,rejected:result.rejected,provenance:result.provenance},null,2);
58:   byId("subset").disabled=!Object.keys(result.selected_stacks).length;
59: }
60: byId("search-form").addEventListener("submit", async event => {
61:   event.preventDefault();discovery=null;subsetPlan=null;byId("results").hidden=true;byId("subset-result").hidden=true;byId("search-button").disabled=true;
62:   try {preview();message("Виконується запит metadata до ASF. Завантаження SLC не запускається.");
63:     discovery=await post("/v1/catalogue/search",{aoi:JSON.parse(byId("aoi").value),start:byId("start").value,end:byId("end").value,
64:       polarization:byId("polarization").value,orbit_direction:byId("direction").value,reference_buffer_m:Number(byId("buffer").value)});
65:     render(discovery);message(`Пошук завершено. ${discovery.selection_status}. Доступність самих файлів не перевірена.`);
66:   }catch(error){message(`Пошук не виконано: ${error.message}. Підставні сцени не використовуються.`,true);}
67:   finally{byId("search-button").disabled=false;}
68: });
69: byId("subset").addEventListener("click",async()=>{if(!discovery)return;byId("subset").disabled=true;try{
70:   message("Пошук metadata bursts для обраних стеків. SLC-пікселі не завантажуються.");subsetPlan=await post("/v1/subsets/prepare",discovery);
71:   byId("subset-result").hidden=false;byId("plan").textContent=JSON.stringify(subsetPlan,null,2);message(`Subset: ${subsetPlan.subset_status}. Це план, не оброблений SLC.`,subsetPlan.subset_status==="BLOCKED");
72: }catch(error){message(error.message,true);}finally{byId("subset").disabled=false;}});
73: byId("export").addEventListener("click",()=>{if(discovery)save(discovery,"sentinel1-discovery.json");});
74: byId("export-plan").addEventListener("click",()=>{if(subsetPlan)save(subsetPlan,"sentinel1-subset-plan.json");});
```

## G01. Немає інтегрованого durable execution/checkpoint layer

### `src/insar_monitor/execution.py:1-13`
```text
1: """TODO [P2.1]: Durable execution state.
2: 
3: Approved source: docs/ARCHITECTURE_APPROVED_UK.md, section A2.
4: Scope: Погоджена state machine, SQL leases, idempotence, cancel/checkpoints; queue не є джерелом істини.
5: 
6: NOT IMPLEMENTED. This file reserves the agreed module boundary only.
7: It contains no processing, network calls, fabricated result, route or worker registration.
8: Implement only after the corresponding TODO.md gate is authorized and validated.
9: Keep current M0.2 module paths and runtime behavior unchanged until then.
10: """
11: 
12: IMPLEMENTED = False
13: TODO_ID = "P2.1"
```

### `src/insar_monitor/artifacts.py:1-13`
```text
1: """TODO [P2.1]: Artifact registry.
2: 
3: Approved source: docs/ARCHITECTURE_APPROVED_UK.md, section A2, A3.
4: Scope: Незмінні inputs/outputs manifests та реєстрація перевірених artifacts; не дублювати наявний локальний RunStore.
5: 
6: NOT IMPLEMENTED. This file reserves the agreed module boundary only.
7: It contains no processing, network calls, fabricated result, route or worker registration.
8: Implement only after the corresponding TODO.md gate is authorized and validated.
9: Keep current M0.2 module paths and runtime behavior unchanged until then.
10: """
11: 
12: IMPLEMENTED = False
13: TODO_ID = "P2.1"
```

### `src/insar_monitor/workers/scheduler.py:1-13`
```text
1: """TODO [P2.1]: Celery/RabbitMQ scheduling.
2: 
3: Approved source: docs/ARCHITECTURE_APPROVED_UK.md, section A1, A2.
4: Scope: Durable queue, PostgreSQL state/leases, bounded CPU/RAM/scratch admission, repeat delivery/cancel; не запускати брокер під час import.
5: 
6: NOT IMPLEMENTED. This file reserves the agreed module boundary only.
7: It contains no processing, network calls, fabricated result, route or worker registration.
8: Implement only after the corresponding TODO.md gate is authorized and validated.
9: Keep current M0.2 module paths and runtime behavior unchanged until then.
10: """
11: 
12: IMPLEMENTED = False
13: TODO_ID = "P2.1"
```

### `src/insar_monitor/workers/sar.py:1-13`
```text
1: """TODO [P2.1]: SAR container worker.
2: 
3: Approved source: docs/ARCHITECTURE_APPROVED_UK.md, section A1, A2.
4: Scope: Immutable manifest -> окремий processor image -> validated artifact manifest, logs/resources; не робити heavy processing у FastAPI.
5: 
6: NOT IMPLEMENTED. This file reserves the agreed module boundary only.
7: It contains no processing, network calls, fabricated result, route or worker registration.
8: Implement only after the corresponding TODO.md gate is authorized and validated.
9: Keep current M0.2 module paths and runtime behavior unchanged until then.
10: """
11: 
12: IMPLEMENTED = False
13: TODO_ID = "P2.1"
```

## G02. Science ledger не є виконуваним quality evaluator

### `src/insar_monitor/quality.py:1-13`
```text
1: """TODO [P2.2]: Scientific quality gates.
2: 
3: Approved source: docs/ARCHITECTURE_APPROVED_UK.md, section G2, H3.
4: Scope: Відокремити metadata/structure від phase/geodetic QA; сформувати reason codes і uncertainty scope без штучного HIGH.
5: 
6: NOT IMPLEMENTED. This file reserves the agreed module boundary only.
7: It contains no processing, network calls, fabricated result, route or worker registration.
8: Implement only after the corresponding TODO.md gate is authorized and validated.
9: Keep current M0.2 module paths and runtime behavior unchanged until then.
10: """
11: 
12: IMPLEMENTED = False
13: TODO_ID = "P2.2"
```

### `scripts/check_p11_closeout.py:1-60`
```text
1: """Conservative P1.1 evidence ledger; missing science gates cannot become PASS."""
2: import hashlib
3: import json
4: import sys
5: from pathlib import Path
6: 
7: repo = Path(__file__).resolve().parents[1]
8: sys.path.insert(0, str(repo / "src"))
9: from insar_monitor.provenance import atomic_json
10: 
11: 
12: def read(name):
13:     path = repo / "work" / name
14:     data = path.read_bytes()
15:     if len(data) > 16*1024**2:
16:         raise RuntimeError("Evidence JSON exceeds ledger bound")
17:     evidence[name] = hashlib.sha256(data).hexdigest()
18:     return json.loads(data)
19: 
20: 
21: evidence = {}
22: pair = read("p11-controlled-offline-pair-v4-20261010.json")
23: samples = read("p11-controlled-sample-equality-20261010.json")
24: imports = read("p11-controlled-input-import-20261010.json")
25: parents = read("parent-slcs-two-pass-20261010-v3.json")
26: live = read("xml-live-resume-ae15a1222eae42439ba027affbbfd820/result.json")
27: orbits = read("precise-orbit-provenance-0df401101f3e4dc7beecc574b93805ae/result.json")
28: official_geometry = read("snap-windows-pair-20261009/cross-epoch-official-eof-20261010.json")
29: ground_mapping = read("common-ground-radar-mapping-v2-20261010.json")
30: observed = read("p11-observed-amplitude-summary-final-20261011.json")
31: third = read("controlled-third-epoch-20261011-73aad3b91d4348a4b71abd94f32aca54/result.json")
32: same_platform = read("same-platform-control-20261011/snap-v4/aoi-patch-diagnostics.json")
33: same_platform_execution = read("same-platform-control-20261011/snap-v4/execution.json")
34: same_platform_samples = read("same-platform-control-20261011/snap-v3/source-equality.json")
35: geometric_phase = read("same-platform-control-20261011/snap-v5-geometric-phase/geometric-phase-audit.json")
36: overlap_phase = read("same-platform-control-20261011/snap-v6-overlap-phase/overlap-phase-audit.json")
37: orbit_phase_controls = read("same-platform-control-20261011/native-orbit-phase-controls.json")
38: within_epoch_ground = read("same-platform-control-20261011/within-epoch-common-ground-amplitude.json")
39: esd_control = read("same-platform-control-20261011/snap-v10-esd-control/esd-audit.json")
40: esd_sensitivity = read("same-platform-control-20261011/esd-estimator-sensitivity.json")
41: esd_blocks = read("same-platform-control-20261011/snap-v19-direct-blocks-ordered-sources/block-audit.json")
42: isce2_reference_metadata = read("isce2-safe-metadata-20210101-20261011.json")
43: isce2_secondary_metadata = read("isce2-safe-metadata-20210113-20261011.json")
44: isce2_payload_windows = read("isce2-safe-window-read-20261011.json")
45: isce2_valid_payload_windows = read("isce2-safe-valid-payload-window-20261011.json")
46: fine_grid_aoi_support = read("kyiv-pilot-2km-aoi-support-5m-20261012.json")
47: one_m_aoi_support = read("kyiv-pilot-2km-aoi-support-1m-20261012.json")
48: approved_layout = read("kyiv-pilot-2km-january-2021-2burst-subset.json")
49: acquisition_attempts = {
50:     name: read(name) for name in (
51:         "p11-authorized-layout-tiff-acquisition-20261012.json",
52:         "p11-authorized-layout-tiff-acquisition-20261012-retry1.json",
53:         "p11-authorized-layout-tiff-acquisition-20261012-retry2.json",
54:         "p11-authorized-layout-tiff-acquisition-20261012-retry3.json",
55:         "p11-authorized-layout-tiff-acquisition-20261012-retry4.json",
56:         "p11-authorized-layout-tiff-acquisition-20261012-retry5.json",
57:         "p11-authorized-layout-tiff-acquisition-20261012-retry6.json",
58:         "p11-authorized-layout-tiff-acquisition-20261012-retry7.json",
59:         "p11-authorized-layout-tiff-acquisition-20261012-retry8.json",
60:         "p11-authorized-layout-tiff-acquisition-20261012-retry9.json",
```

## G03. Core processor adapters і PS/SBAS workflows не завершені

### `src/insar_monitor/processing/isce2.py:1-13`
```text
1: """TODO [P1.3]: ISCE2 topsStack adapter.
2: 
3: Approved source: docs/ARCHITECTURE_APPROVED_UK.md, section B2, C.
4: Scope: Окремий pinned image, SLC/IFG workflows, ESD/overlap diagnostics, commands/logs/resources; адаптер не виконується в HTTP.
5: 
6: NOT IMPLEMENTED. This file reserves the agreed module boundary only.
7: It contains no processing, network calls, fabricated result, route or worker registration.
8: Implement only after the corresponding TODO.md gate is authorized and validated.
9: Keep current M0.2 module paths and runtime behavior unchanged until then.
10: """
11: 
12: IMPLEMENTED = False
13: TODO_ID = "P1.3"
```

### `src/insar_monitor/processing/mintpy.py:1-13`
```text
1: """TODO [P1.4]: MintPy time-series adapter.
2: 
3: Approved source: docs/ARCHITECTURE_APPROVED_UK.md, section B4, C.
4: Scope: Приймати валідовані unwrapped IFG/geometry, виконувати inversion/corrections, зберігати native artifacts; не приймати raw SLC як готовий input.
5: 
6: NOT IMPLEMENTED. This file reserves the agreed module boundary only.
7: It contains no processing, network calls, fabricated result, route or worker registration.
8: Implement only after the corresponding TODO.md gate is authorized and validated.
9: Keep current M0.2 module paths and runtime behavior unchanged until then.
10: """
11: 
12: IMPLEMENTED = False
13: TODO_ID = "P1.4"
```

### `src/insar_monitor/processing/stamps.py:1-13`
```text
1: """TODO [P3.1]: StaMPS adapter and ISCE2 bridge.
2: 
3: Approved source: docs/ARCHITECTURE_APPROVED_UK.md, section B3, C.
4: Scope: Validated merged slc_stack bridge, MATLAB/compiled tool environment, native artifacts; не використовувати unfinished slc_stack_burst.
5: 
6: NOT IMPLEMENTED. This file reserves the agreed module boundary only.
7: It contains no processing, network calls, fabricated result, route or worker registration.
8: Implement only after the corresponding TODO.md gate is authorized and validated.
9: Keep current M0.2 module paths and runtime behavior unchanged until then.
10: """
11: 
12: IMPLEMENTED = False
13: TODO_ID = "P3.1"
```

### `src/insar_monitor/processing/ps.py:1-13`
```text
1: """TODO [P3.1]: Classic PS orchestration.
2: 
3: Approved source: docs/ARCHITECTURE_APPROVED_UK.md, section B3.
4: Scope: Amplitude/phase PS candidate screening, StaMPS selection/weeding/unwrapping/corrections і LOS QA; не генерувати PS штучно.
5: 
6: NOT IMPLEMENTED. This file reserves the agreed module boundary only.
7: It contains no processing, network calls, fabricated result, route or worker registration.
8: Implement only after the corresponding TODO.md gate is authorized and validated.
9: Keep current M0.2 module paths and runtime behavior unchanged until then.
10: """
11: 
12: IMPLEMENTED = False
13: TODO_ID = "P3.1"
```

### `src/insar_monitor/processing/sbas.py:1-13`
```text
1: """TODO [P1.4]: SBAS orchestration.
2: 
3: Approved source: docs/ARCHITECTURE_APPROVED_UK.md, section B4.
4: Scope: Реальні baselines/IFG/coherence/filtering/unwrap, graph/component/closure QA і MintPy; наявний network.py лишається graph primitive.
5: 
6: NOT IMPLEMENTED. This file reserves the agreed module boundary only.
7: It contains no processing, network calls, fabricated result, route or worker registration.
8: Implement only after the corresponding TODO.md gate is authorized and validated.
9: Keep current M0.2 module paths and runtime behavior unchanged until then.
10: """
11: 
12: IMPLEMENTED = False
13: TODO_ID = "P1.4"
```

## G04. Не інтегровані GNSS controls, datum, collocation і reference validation

### `src/insar_monitor/controls.py:1-13`
```text
1: """TODO [P2.2]: GNSS / leveling controls.
2: 
3: Approved source: docs/ARCHITECTURE_APPROVED_UK.md, section E4, F2.
4: Scope: Імпорт незалежних controls із CRS, height datum, UTC, units, covariance і withheld validation; не вигадувати unsupported file schema.
5: 
6: NOT IMPLEMENTED. This file reserves the agreed module boundary only.
7: It contains no processing, network calls, fabricated result, route or worker registration.
8: Implement only after the corresponding TODO.md gate is authorized and validated.
9: Keep current M0.2 module paths and runtime behavior unchanged until then.
10: """
11: 
12: IMPLEMENTED = False
13: TODO_ID = "P2.2"
```

### `src/insar_monitor/geodesy/datum.py:1-13`
```text
1: """TODO [P2.2]: Common geodetic datum.
2: 
3: Approved source: docs/ARCHITECTURE_APPROVED_UK.md, section E4, F2.
4: Scope: Зовнішня прив’язка і versioned reference products; raw LOS не переписується, gauge ambiguity та uncertainty явні.
5: 
6: NOT IMPLEMENTED. This file reserves the agreed module boundary only.
7: It contains no processing, network calls, fabricated result, route or worker registration.
8: Implement only after the corresponding TODO.md gate is authorized and validated.
9: Keep current M0.2 module paths and runtime behavior unchanged until then.
10: """
11: 
12: IMPLEMENTED = False
13: TODO_ID = "P2.2"
```

### `src/insar_monitor/geodesy/collocation.py:1-13`
```text
1: """TODO [P2.2]: ASC/DESC spatial-temporal harmonization.
2: 
3: Approved source: docs/ARCHITECTURE_APPROVED_UK.md, section F2.
4: Scope: Сумісна physical support, actual dates, спільні velocity interval/model, MODEL_EVALUATED labels і north uncertainty; nearest PS не достатньо.
5: 
6: NOT IMPLEMENTED. This file reserves the agreed module boundary only.
7: It contains no processing, network calls, fabricated result, route or worker registration.
8: Implement only after the corresponding TODO.md gate is authorized and validated.
9: Keep current M0.2 module paths and runtime behavior unchanged until then.
10: """
11: 
12: IMPLEMENTED = False
13: TODO_ID = "P2.2"
```

### `src/insar_monitor/geodesy/reference_validation.py:1-13`
```text
1: """TODO [P2.2]: Reference-network validation.
2: 
3: Approved source: docs/ARCHITECTURE_APPROVED_UK.md, section E2-E4.
4: Scope: External controls, holdout/cluster sensitivity, alternative reference versioning; internal screening reference.py не доводить нерухомість.
5: 
6: NOT IMPLEMENTED. This file reserves the agreed module boundary only.
7: It contains no processing, network calls, fabricated result, route or worker registration.
8: Implement only after the corresponding TODO.md gate is authorized and validated.
9: Keep current M0.2 module paths and runtime behavior unchanged until then.
10: """
11: 
12: IMPLEMENTED = False
13: TODO_ID = "P2.2"
```

## G05. Повний application profile не має погоджених persistence/publication layers

### `src/insar_monitor/storage/postgres.py:1-13`
```text
1: """TODO [P2.1]: PostgreSQL/PostGIS persistence.
2: 
3: Approved source: docs/ARCHITECTURE_APPROVED_UK.md, section A3.
4: Scope: Погоджені metadata/spatial entities, транзакції/leases/індекси; migrations ще треба спроектувати в межах existing entity list.
5: 
6: NOT IMPLEMENTED. This file reserves the agreed module boundary only.
7: It contains no processing, network calls, fabricated result, route or worker registration.
8: Implement only after the corresponding TODO.md gate is authorized and validated.
9: Keep current M0.2 module paths and runtime behavior unchanged until then.
10: """
11: 
12: IMPLEMENTED = False
13: TODO_ID = "P2.1"
```

### `src/insar_monitor/storage/object_store.py:1-13`
```text
1: """TODO [P2.1]: S3-compatible object storage.
2: 
3: Approved source: docs/ARCHITECTURE_APPROVED_UK.md, section A3, A4.
4: Scope: Immutable artifacts, staged writes, checksums, isolation і короткоживучі URL; не замінювати локальний validated cache автоматично.
5: 
6: NOT IMPLEMENTED. This file reserves the agreed module boundary only.
7: It contains no processing, network calls, fabricated result, route or worker registration.
8: Implement only after the corresponding TODO.md gate is authorized and validated.
9: Keep current M0.2 module paths and runtime behavior unchanged until then.
10: """
11: 
12: IMPLEMENTED = False
13: TODO_ID = "P2.1"
```

### `src/insar_monitor/storage/timeseries.py:1-13`
```text
1: """TODO [P2.1]: Chunked time-series storage.
2: 
3: Approved source: docs/ARCHITECTURE_APPROVED_UK.md, section A3.
4: Scope: Зберегти native HDF5 та versioned chunked arrays, quantity/units/datum/support; формат/версія потребують перевірки, не вигаданого writer.
5: 
6: NOT IMPLEMENTED. This file reserves the agreed module boundary only.
7: It contains no processing, network calls, fabricated result, route or worker registration.
8: Implement only after the corresponding TODO.md gate is authorized and validated.
9: Keep current M0.2 module paths and runtime behavior unchanged until then.
10: """
11: 
12: IMPLEMENTED = False
13: TODO_ID = "P2.1"
```

### `src/insar_monitor/publication.py:1-13`
```text
1: """TODO [P2.3]: Maps, point series and exports.
2: 
3: Approved source: docs/ARCHITECTURE_APPROVED_UK.md, section G1.
4: Scope: Публікація accepted products, spatial queries/tiles та GeoJSON/KML/GeoPackage/CSV із quantity/units/datum/quality.
5: 
6: NOT IMPLEMENTED. This file reserves the agreed module boundary only.
7: It contains no processing, network calls, fabricated result, route or worker registration.
8: Implement only after the corresponding TODO.md gate is authorized and validated.
9: Keep current M0.2 module paths and runtime behavior unchanged until then.
10: """
11: 
12: IMPLEMENTED = False
13: TODO_ID = "P2.3"
```

### `src/insar_monitor/projects.py:1-13`
```text
1: """TODO [P2.1]: Projects service.
2: 
3: Approved source: docs/ARCHITECTURE_APPROVED_UK.md, section A1, A3.
4: Scope: Версії проєктів/AOI та доступ до погоджених сутностей через PostgreSQL/PostGIS; без вигаданих готових таблиць.
5: 
6: NOT IMPLEMENTED. This file reserves the agreed module boundary only.
7: It contains no processing, network calls, fabricated result, route or worker registration.
8: Implement only after the corresponding TODO.md gate is authorized and validated.
9: Keep current M0.2 module paths and runtime behavior unchanged until then.
10: """
11: 
12: IMPLEMENTED = False
13: TODO_ID = "P2.1"
```

## G06. AUTO, production map UI та forecasting - окремі необов’язкові гілки

### `src/insar_monitor/processing/auto.py:1-13`
```text
1: """TODO [P3.2]: PS/SBAS pilot selection.
2: 
3: Approved source: docs/ARCHITECTURE_APPROVED_UK.md, section B5.
4: Scope: Обмежений справжній pilot, виміряні indicators і обґрунтований вибір або відмова; не підмінювати land-cover правилом.
5: 
6: NOT IMPLEMENTED. This file reserves the agreed module boundary only.
7: It contains no processing, network calls, fabricated result, route or worker registration.
8: Implement only after the corresponding TODO.md gate is authorized and validated.
9: Keep current M0.2 module paths and runtime behavior unchanged until then.
10: """
11: 
12: IMPLEMENTED = False
13: TODO_ID = "P3.2"
```

### `src/insar_monitor/forecasting/models.py:1-13`
```text
1: """TODO [P4.1]: Forecasting model interfaces.
2: 
3: Approved source: docs/ARCHITECTURE_APPROVED_UK.md, section G3.
4: Scope: Спершу persistence/linear/Kalman, згодом ARIMA/SVR/Random Forest/XGBoost/LSTM/GRU/TCN/Transformer; dependencies лише за потреби.
5: 
6: NOT IMPLEMENTED. This file reserves the agreed module boundary only.
7: It contains no processing, network calls, fabricated result, route or worker registration.
8: Implement only after the corresponding TODO.md gate is authorized and validated.
9: Keep current M0.2 module paths and runtime behavior unchanged until then.
10: """
11: 
12: IMPLEMENTED = False
13: TODO_ID = "P4.1"
```

### `src/insar_monitor/forecasting/evaluation.py:1-13`
```text
1: """TODO [P4.1]: Rolling-origin forecast evaluation.
2: 
3: Approved source: docs/ARCHITECTURE_APPROVED_UK.md, section G3.
4: Scope: Єдині horizons/metrics, intervals, missing/event flags, prefix/data-vintage leakage checks; не виправляти поганий InSAR прогнозом.
5: 
6: NOT IMPLEMENTED. This file reserves the agreed module boundary only.
7: It contains no processing, network calls, fabricated result, route or worker registration.
8: Implement only after the corresponding TODO.md gate is authorized and validated.
9: Keep current M0.2 module paths and runtime behavior unchanged until then.
10: """
11: 
12: IMPLEMENTED = False
13: TODO_ID = "P4.1"
```
