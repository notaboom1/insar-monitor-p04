const assert = require('node:assert/strict');
const {rasterReportSummary} = require('../../src/insar_monitor/web/diagnostic_report.js');
const valid = {status:'RASTER_AOI_SIGNAL_SUPPORT_DIAGNOSED_NOT_INSAR_READY',scientific_validation:'NOT_VALIDATED',
  aoi_pixel_centres:4,outside_aoi_pixel_centres:2,inside_signal_present:3,inside_zero_complex_amplitude:1,
  inside_signal_nodata:0,shape_lines_samples:[2,3],grid_alignment:'ENVI_HEADER_GRIDS_MATCH_DECLARATION'};
assert.equal(rasterReportSummary(valid).counts.inside_signal_present,3);
assert.equal(rasterReportSummary(valid).gridVerified,true);
assert.equal(rasterReportSummary({...valid,grid_alignment:'CALLER_DECLARED_NOT_VERIFIED'}).gridVerified,false);
assert.equal(rasterReportSummary({...valid,inside_signal_present:2,inside_signal_nodata:1}).counts.inside_signal_nodata,1);
for (const defect of [{aoi_pixel_centres:5},{inside_signal_present:-1},{inside_signal_present:'3'},
  {shape_lines_samples:[2,4]},{scientific_validation:'PASSED'},{grid_alignment:'UNKNOWN'}, {inside_signal_nodata:NaN}]) {
  assert.throws(()=>rasterReportSummary({...valid,...defect}));
}
console.log('11 report-summary assertions passed');
const {rasterVerificationSummary} = require('../../src/insar_monitor/web/diagnostic_report.js');
const digest='a'.repeat(64);
const verified={status:'RASTER_REPORT_INPUT_HASHES_VERIFIED_NOT_INSAR_READY',scientific_validation:'NOT_VALIDATED',report_sha256:digest,input_checks:[{path:'signal.img',result:'MATCH'}],failed_input_checks:0};
assert.equal(rasterVerificationSummary(verified,digest).failures.length,0);
assert.throws(()=>rasterVerificationSummary(verified,'b'.repeat(64)));
assert.throws(()=>rasterVerificationSummary({...verified,failed_input_checks:1},digest));
const changed={...verified,status:'RASTER_REPORT_INPUTS_CHANGED_OR_MISSING',input_checks:[{path:'signal.img',result:'MISSING'}],failed_input_checks:1};
assert.equal(rasterVerificationSummary(changed,digest).failures.length,1);
assert.throws(()=>rasterVerificationSummary({...verified,input_checks:[]},digest));
console.log('5 verification-summary assertions passed');
