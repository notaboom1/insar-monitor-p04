function export_stamps_reference(output_file, point_ids, dates, displacement_mm, velocity_mm_year, component_labels, metadata)
%EXPORT_STAMPS_REFERENCE Explicit reference export for the PS-InSAR comparator.
% This helper is original integration code, not copied from StaMPS.
% Supply selected stable point IDs and already verified LOS arrays in mm and
% mm/year. No workspace variables, units, phase signs, or datums are guessed.
% dates accepts MATLAB datenums or YYYYMMDD numbers/strings. displacement_mm
% must be points x dates. Use the same input-stack SHA-256 as the candidate.
% metadata must declare wavelength_m, los_positive, displacement_units='mm',
% velocity_units='mm/year', upstream_repository, upstream_commit (exact SHA),
% source_input_sha256, and validation_source='StaMPS' or 'independent_control'.
% Also provide phase_convention/year_days when the candidate declares them.

point_ids = point_ids(:);
velocity_mm_year = velocity_mm_year(:);
component_labels = component_labels(:);
assert(numel(unique(point_ids)) == numel(point_ids), 'Point IDs must be unique');
assert(all(isfinite(point_ids)) && all(point_ids == fix(point_ids)), 'Point IDs must be finite integers');
assert(all(component_labels >= 0) && all(component_labels == fix(component_labels)), 'Component labels must be nonnegative integers');
if isnumeric(dates)
    dates = dates(:);
    assert(all(isfinite(dates)) && all(dates == fix(dates)), 'Dates must be whole calendar days');
    if all(dates >= 10000000)
        date_text = cellstr(num2str(dates, '%08d'));
        date_numbers = datenum(date_text, 'yyyymmdd');
        assert(all(strcmp(cellstr(datestr(date_numbers, 'yyyymmdd')), date_text)), 'Invalid calendar date');
    else
        assert(all(dates < 10000000), 'Do not mix datenums and YYYYMMDD values');
        date_numbers = dates;
    end
else
    date_text = cellstr(dates);
    date_numbers = datenum(date_text, 'yyyymmdd');
    assert(all(strcmp(cellstr(datestr(date_numbers, 'yyyymmdd')), date_text)), 'Invalid calendar date');
end
assert(all(diff(date_numbers) > 0), 'Dates must be unique and increasing');
dates_yyyymmdd = cellstr(datestr(date_numbers, 'yyyymmdd'));
assert(isequal(size(displacement_mm), [numel(point_ids), numel(date_numbers)]), 'Displacement must be points x dates');
assert(numel(velocity_mm_year) == numel(point_ids), 'Velocity point count differs');
assert(numel(component_labels) == numel(point_ids), 'Component point count differs');
required = {'wavelength_m','los_positive','displacement_units','velocity_units', ...
    'upstream_repository','upstream_commit','source_input_sha256','validation_source'};
for i = 1:numel(required)
    assert(isfield(metadata, required{i}), ['Missing metadata: ' required{i}]);
end
assert(strcmp(metadata.displacement_units, 'mm'), 'Displacement units must be mm');
assert(strcmp(metadata.velocity_units, 'mm/year'), 'Velocity units must be mm/year');
assert(~isempty(regexp(metadata.upstream_commit, '^[0-9a-fA-F]{40}$', 'once')), 'Pin an exact upstream Git commit');
assert(~isempty(regexp(metadata.source_input_sha256, '^[0-9a-fA-F]{64}$', 'once')), 'Provide the exact input SHA-256');
assert(ismember(metadata.validation_source, {'StaMPS','independent_control'}), 'Unknown validation source');
assert(ismember(metadata.los_positive, {'towards_satellite','away_from_satellite'}), 'Declare the LOS sign');
assert(isfinite(metadata.wavelength_m) && metadata.wavelength_m > 0, 'Invalid radar wavelength');
reference_schema = 'psinsar.reference/1';
metadata_json = jsonencode(metadata);
fit_ok = isfinite(velocity_mm_year);
save(output_file, 'reference_schema', 'point_ids', 'dates_yyyymmdd', ...
    'displacement_mm', 'velocity_mm_year', 'component_labels', 'metadata_json', 'fit_ok', '-v7');
end
