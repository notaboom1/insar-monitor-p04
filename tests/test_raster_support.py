import numpy as np
import pytest

from insar_monitor.raster_support import aoi_pixel_centre_mask


def polygon(rings):
    return {'type':'Polygon', 'coordinates':rings}


def test_centres_exclude_outer_and_hole_boundaries():
    # Binary-exact fractions test boundary semantics without decimal rounding.
    aoi=polygon([[[0,0],[.25,0],[.25,.25],[0,.25],[0,0]],
                 [[.0625,.0625],[.1875,.0625],[.1875,.1875],[.0625,.1875],[.0625,.0625]]])
    mask=aoi_pixel_centre_mask(aoi,(5,5),(-.03125,.0625,0,-.03125,0,.0625),4326)
    # Centres on 0 and .25 are outer boundary; all remaining except hole are
    # on hole boundary or within it. Nothing is admitted by a tolerance buffer.
    assert not mask.any()


def test_rotated_affine_uses_both_off_diagonal_coefficients():
    aoi=polygon([[[.017,.022],[.019,.022],[.019,.023],[.017,.023],[.017,.022]]])
    mask=aoi_pixel_centre_mask(aoi,(2,2),(.01,.01,.005,.02,.004,.001),4326)
    assert np.array_equal(mask,[[True,False],[False,False]])


def test_hole_and_multipart_support():
    aoi={'type':'MultiPolygon','coordinates':[
        [[[0,0],[.02,0],[.02,.02],[0,.02],[0,0]]],
        [[[.03,0],[.04,0],[.04,.02],[.03,.02],[.03,0]]]]}
    mask=aoi_pixel_centre_mask(aoi,(2,4),(0,.01,0,0,0,.01),'EPSG:4326')
    assert np.array_equal(mask,[[True,True,False,True],[True,True,False,True]])


@pytest.mark.parametrize('shape,gt,crs',[
    ((True,2),(0,1,0,0,0,-1),4326),
    ((0,2),(0,1,0,0,0,-1),4326),
    ((4001,4000),(0,1,0,0,0,-1),4326),
    ((1,131073),(0,1,0,0,0,-1),4326),
    ((2,2),(0,1,2,0,2,4),4326),
    ((2,2),(0,1,0,float('nan'),0,-1),4326),
    ((2,2),(0,True,0,0,0,-1),4326),
    ((2,2),(0,1,0,0,0,-1),'not-a-crs'),
])
def test_bad_inputs_fail_before_allocating(shape,gt,crs):
    aoi=polygon([[[0,0],[.01,0],[.01,.01],[0,.01],[0,0]]])
    with pytest.raises(ValueError):
        aoi_pixel_centre_mask(aoi,shape,gt,crs)
