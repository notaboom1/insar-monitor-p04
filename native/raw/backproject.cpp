// Time-domain SAR focusing on an explicit ECEF ground grid.
// New implementation, Apache-2.0. No process, allocation or exception crosses ABI.
#include "../isce2_s1_native.h"
#include <cmath>
#include <complex>
#include <cstdint>

namespace {
constexpr double C = 299792458.0;
constexpr double PI = 3.1415926535897932384626433832795;
constexpr double OMEGA = 7.2921150e-5;
double norm3(const double *a, const double *b) {
    double s=0.; for(int j=0;j<3;++j) { double d=a[j]-b[j];s+=d*d; }
    return std::sqrt(s);
}
void rotate(const double *p, double angle, double *out) {
    const double c=std::cos(angle),s=std::sin(angle);
    out[0]=c*p[0]-s*p[1];out[1]=s*p[0]+c*p[1];out[2]=p[2];
}
double sinc(double x) { return std::abs(x)<1e-12 ? 1. : std::sin(PI*x)/(PI*x); }

double propagation_delay(const double *xyz, const double *p,
    const double *v,const double *a, bool bistatic) {
    if(!bistatic) return 2.*norm3(xyz,p)/C;
    // Ground and receive platform are transformed into the transmit-time
    // ECEF orientation. This accounts for Earth rotation during flight.
    double scatter=norm3(xyz,p)/C, q[3], rx[3], rx_fixed[3];
    for(int k=0;k<3;++k) { rotate(xyz,OMEGA*scatter,q);scatter=norm3(q,p)/C; }
    rotate(xyz,OMEGA*scatter,q);
    double delay=2.*scatter;
    for(int k=0;k<4;++k) {
        for(int j=0;j<3;++j) rx_fixed[j]=p[j]+v[j]*delay+.5*a[j]*delay*delay;
        rotate(rx_fixed,OMEGA*delay,rx);
        delay=scatter+norm3(q,rx)/C;
    }
    return delay;
}
}

static int backproject_impl(
    int64_t pulses,int64_t samples,const float *compressed,const uint8_t *valid,
    const double *positions,const double *velocities,const double *accelerations,
    const double *delay_start,const double *sample_rate,const double *range_carrier,
    const double *pulse_weights,int64_t points,const double *xyz,double frequency,
    int32_t half_width,int32_t bistatic,float *output,uint32_t *counts,double *weight_sum,
    const float *response,const uint8_t *illuminated,double *noise_weight_sum,
    const double *range_noise_covariance,const double *reference_input_power,
    double *raw_noise_sum,double *reference_noise_sum,
    const double *psf_area_weight,double *psf_area_sum,
    const double *rcs_amplitude_gain,double *rcs_gain_sum) {
    if(pulses<1 || samples<2 || points<1 || !compressed || !valid || !positions ||
       !velocities || !accelerations || !delay_start || !sample_rate || !range_carrier ||
       !pulse_weights || !xyz || !output || !counts || !weight_sum ||
       !std::isfinite(frequency) || frequency<=0 || half_width<2 || half_width>32 ||
       pulses>1000000 || samples>10000000 || pulses>INT64_MAX/samples ||
       points>INT64_MAX/2/pulses || ((response==nullptr)!=(illuminated==nullptr)) ||
       ((range_noise_covariance==nullptr)!=(raw_noise_sum==nullptr)) ||
       ((reference_input_power==nullptr)!=(reference_noise_sum==nullptr)) ||
       (reference_input_power && !range_noise_covariance) ||
       ((psf_area_weight==nullptr)!=(psf_area_sum==nullptr)) ||
       ((rcs_amplitude_gain==nullptr)!=(rcs_gain_sum==nullptr))) return 1;
    for(int64_t j=0;j<pulses;++j) {
        if(!std::isfinite(sample_rate[j]) || sample_rate[j]<=0 ||
           !std::isfinite(delay_start[j]) || !std::isfinite(range_carrier[j]) ||
           !std::isfinite(pulse_weights[j]) || pulse_weights[j]<0) return 1;
        for(int a=0;a<3;++a)
            if(!std::isfinite(positions[3*j+a]) || !std::isfinite(velocities[3*j+a]) ||
               !std::isfinite(accelerations[3*j+a])) return 1;
    }
    for(int64_t k=0;k<points;++k) {
        std::complex<double> sum(0.,0.);
        double norm=0.,noise_norm=0.,raw_noise=0.,reference_noise=0.,psf_area=0.,rcs_gain=0.;uint32_t count=0;
        const double *q=xyz+3*k;
        if(std::isfinite(q[0]) && std::isfinite(q[1]) && std::isfinite(q[2])) {
            for(int64_t j=0;j<pulses;++j) {
                if(pulse_weights[j]==0) continue;
                std::complex<double> h(1.,0.);
                double h2=1.;
                if(response) {
                    const int64_t observation=j*points+k;
                    if(!illuminated[observation]) continue;
                    h={response[2*observation],response[2*observation+1]};
                    h2=std::norm(h);
                    if(!std::isfinite(h2)) return 1;
                    if(h2==0.) continue;
                }
                const double delay=propagation_delay(q,positions+3*j,velocities+3*j,
                                                     accelerations+3*j,bistatic!=0);
                const double index=(delay-delay_start[j])*sample_rate[j];
                if(!std::isfinite(index) || index<0 || index>samples-1) continue;
                const int64_t base=static_cast<int64_t>(std::floor(index));
                std::complex<double> value(0.,0.);double den=0.;bool good=true;
                std::complex<double> coefficients[64]{};
                for(int d=1-half_width;d<=half_width;++d) {
                    const int64_t x=base+d;const double delta=index-x;
                    if(std::abs(delta)>=half_width) continue;
                    const double w=sinc(delta)*sinc(delta/half_width);
                    if(std::abs(w)<1e-12) continue;
                    if(x<0 || x>=samples || !valid[j*samples+x]) { good=false;break; }
                    const int64_t offset=2*(j*samples+x);
                    const double re=compressed[offset],im=compressed[offset+1];
                    if(!std::isfinite(re) || !std::isfinite(im)) { good=false;break; }
                    const double correction=2.*PI*range_carrier[j]/sample_rate[j]*delta;
                    const auto coefficient=w*std::polar(1.,correction);
                    value+=std::complex<double>(re,im)*coefficient;den+=w;
                    if(range_noise_covariance)coefficients[d+half_width-1]=coefficient;
                }
                if(!good || std::abs(den)<1e-10) continue;
                const double angle=std::remainder(2.*PI*frequency*delay,2.*PI);
                sum+=pulse_weights[j]*std::conj(h)*(value/den)*std::polar(1.,angle);
                norm+=pulse_weights[j]*h2;
                noise_norm+=pulse_weights[j]*pulse_weights[j]*h2;
                if(psf_area_weight) {
                    const double area=psf_area_weight[j*points+k];
                    if(!std::isfinite(area) || area<0) return 1;
                    psf_area+=pulse_weights[j]*pulse_weights[j]*h2*area;
                }
                if(rcs_amplitude_gain) {
                    const double gain=rcs_amplitude_gain[j*points+k];
                    if(!std::isfinite(gain) || gain<=0) return 1;
                    rcs_gain+=pulse_weights[j]*h2*gain;
                }
                if(range_noise_covariance) {
                    const int taps=2*half_width;
                    const double *covariance=range_noise_covariance+2*j*taps;
                    if(!std::isfinite(covariance[0]) || covariance[0]<0) return 1;
                    double variance=0.;
                    for(int a=0;a<taps;++a)variance+=std::norm(coefficients[a])*covariance[0];
                    for(int lag=1;lag<taps;++lag) {
                        const std::complex<double> cov(covariance[2*lag],covariance[2*lag+1]);
                        if(!std::isfinite(cov.real()) || !std::isfinite(cov.imag())) return 1;
                        std::complex<double> products(0.,0.);
                        for(int a=lag;a<taps;++a)products+=coefficients[a]*std::conj(coefficients[a-lag]);
                        variance+=2.*(cov*products).real();
                    }
                    variance/=den*den;
                    if(!std::isfinite(variance) || variance < -1e-9*covariance[0]) return 1;
                    variance=std::fmax(0.,variance);
                    const double contribution=pulse_weights[j]*pulse_weights[j]*h2*variance;
                    raw_noise+=contribution;
                    if(reference_input_power) {
                        const double power=reference_input_power[j*points+k];
                        if(!std::isfinite(power) || power<0) return 1;
                        reference_noise+=contribution*power;
                    }
                }
                ++count;
            }
        }
        if(norm>0)sum/=norm;
        output[2*k]=static_cast<float>(sum.real());output[2*k+1]=static_cast<float>(sum.imag());
        counts[k]=count;weight_sum[k]=norm;
        if(noise_weight_sum) noise_weight_sum[k]=noise_norm;
        if(raw_noise_sum) raw_noise_sum[k]=raw_noise;
        if(reference_noise_sum) reference_noise_sum[k]=reference_noise;
        if(psf_area_sum) psf_area_sum[k]=psf_area;
        if(rcs_gain_sum) rcs_gain_sum[k]=rcs_gain;
    }
    return 0;
}

// ABI 1 remains unchanged for callers that deliberately use nominal focusing.
extern "C" S1_API int s1_backproject(
    int64_t pulses,int64_t samples,const float *compressed,const uint8_t *valid,
    const double *positions,const double *velocities,const double *accelerations,
    const double *delay_start,const double *sample_rate,const double *range_carrier,
    const double *pulse_weights,int64_t points,const double *xyz,double frequency,
    int32_t half_width,int32_t bistatic,float *output,uint32_t *counts,double *weight_sum) {
    return backproject_impl(pulses,samples,compressed,valid,positions,velocities,
        accelerations,delay_start,sample_rate,range_carrier,pulse_weights,points,
        xyz,frequency,half_width,bistatic,output,counts,weight_sum,
        nullptr,nullptr,nullptr,nullptr,nullptr,nullptr,nullptr,nullptr,nullptr,nullptr,nullptr);
}

// A complex forward VOLTAGE response h for every (pulse,point), pulse-major.
// Estimate a by sum(w*conj(h)*s)/sum(w*|h|^2), never by unstable pointwise 1/h.
// noise_weight_sum is sum(w^2*|h|^2); it excludes range-filter/interpolation
// covariance and is not, by itself, a complete thermal-noise correction.
extern "C" S1_API int s1_backproject_calibrated(
    int64_t pulses,int64_t samples,const float *compressed,const uint8_t *valid,
    const double *positions,const double *velocities,const double *accelerations,
    const double *delay_start,const double *sample_rate,const double *range_carrier,
    const double *pulse_weights,int64_t points,const double *xyz,double frequency,
    int32_t half_width,int32_t bistatic,const float *response,const uint8_t *illuminated,
    float *output,uint32_t *counts,double *weight_sum,double *noise_weight_sum,
    const double *range_noise_covariance,const double *reference_input_power,
    double *raw_noise_sum,double *reference_noise_sum,
    const double *psf_area_weight,double *psf_area_sum,
    const double *rcs_amplitude_gain,double *rcs_gain_sum) {
    if(!response || !illuminated || !noise_weight_sum) return 1;
    return backproject_impl(pulses,samples,compressed,valid,positions,velocities,
        accelerations,delay_start,sample_rate,range_carrier,pulse_weights,points,
        xyz,frequency,half_width,bistatic,output,counts,weight_sum,
        response,illuminated,noise_weight_sum,range_noise_covariance,reference_input_power,
        raw_noise_sum,reference_noise_sum,psf_area_weight,psf_area_sum,rcs_amplitude_gain,rcs_gain_sum);
}
