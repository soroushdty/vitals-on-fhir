# Standards and related work

## Standards

- [HL7 FHIR R4](https://hl7.org/fhir/R4/) and the [US Core](https://www.hl7.org/fhir/us/core/) vital-signs profiles (checked against US Core 9.0.0)
- [LOINC](https://loinc.org/) `8867-4` (Heart rate) and [UCUM](https://ucum.org/) units
- Bluetooth SIG Heart Rate Service / Heart Rate Measurement characteristic (`0x180D` / `0x2A37`)
- [HL7 Personal Health Device (PHD) Implementation Guide](https://hl7.org/fhir/uv/phd/) 2.0.0: the `phd` Observation category marks patient-generated data, and the `HTEST` security label marks simulated data ([ADR-0002](adr-0002-mark-patient-generated-and-simulated-observations.md))

## Guidance on bringing PGHD into the EHR

Two papers frame what a gateway like this one owes the EHR that receives its data.
The recommendations are the authors' own; how they apply here is ours. Wording from a
paper is either quoted or marked *(paraphrased)*.

- **Dinh-Le et al. (2019) [1]**, a scoping review of wearable data in EHRs, names three
  barriers: patient privacy, lack of system interoperability, and data overload
  *(paraphrased)*.
- **Nichols et al., IFCC C-MHBLM (2024) [2]** give consensus recommendations covering
  where the data is stored and displayed, privacy, data security, quality assurance,
  alert triggers, staff training, and collaboration with industry *(paraphrased)*.

The review that compared the repository with both papers is in
[brief-standards-alignment.md](brief-standards-alignment.md). Where each recommendation
stands:

| Recommendation | Where it stands |
|---|---|
| Interoperability: standard formats and codes [1], [2] | FHIR R4 with US Core profiles, validated in CI ([conformance.md](conformance.md)); every `Device.identifier.system` is an absolute URI (#10) |
| Tell patient-generated data from clinician-recorded vitals [2] | `phd` category and `performer` = Patient; simulated data labelled `HTEST` ([ADR-0002](adr-0002-mark-patient-generated-and-simulated-observations.md)) |
| Quality assurance [2] | Device-flagged readings rejected ([ADR-0005](adr-0005-honour-device-reported-measurement-status.md)); readings kept and rejected, by reason, are counted and shown on the dashboard and at `GET /reading-counts` ([fhir-api.md](fhir-api.md#reading-counts), #80) |
| The right patient's record [2] | Multi-user cuffs and scales record only the configured user ([ADR-0004](adr-0004-attribute-multi-user-device-readings.md)) |
| Data overload [1], summaries [2] | Heart-rate aggregation before an EHR: [#79](https://github.com/soroushdty/vitals-on-fhir/issues/79) |
| Device validation and calibration [2] | Evidence per device: [#81](https://github.com/soroushdty/vitals-on-fhir/issues/81) |
| Privacy and security [1], [2] | Token-protected, localhost by default, limits stated in the README; TLS, audit and access control before remote access: [#9](https://github.com/soroushdty/vitals-on-fhir/issues/9) |
| Alert triggers for critical conditions [2] | **Non-goal**, see below |
| Staff training programs [2] | **Non-goal**, see below |

### Deliberate non-goals

- **Alert triggers.** Nichols et al. [2] recommend alert triggers for critical
  conditions *(paraphrased)*. Deciding that a reading is critical, and whom to alert, is
  clinical decision support, which [`product.md`](../.kiro/steering/product.md) puts
  permanently out of scope. The service converts readings into FHIR and passes them on
  unchanged; alerting belongs to the system that receives them. Its plausibility checks
  only reject values a device could not have measured on a living person; they are not
  clinical thresholds.
- **Staff training.** Nichols et al. [2] recommend training programs for the staff who
  use the data *(paraphrased)*. That is a duty of the organisation that deploys a
  system, not of a software component, and this project is a research and educational
  proof-of-concept that is not deployed clinically (README). The documentation states
  what the data is and is not (patient-generated, simulated when it is, not a medical
  device) so that a deployer's training can rely on it.

## Related work

- Open-source HL7 FHIR framework for real-time biomedical signal acquisition (MDPI *Applied Sciences*, 2025): <https://www.mdpi.com/2076-3417/15/23/12803>
- Medplum, "From BLE to FHIR": <https://www.medplum.com/blog/ble-to-fhir-anybio-medplum>
- Gadgetbridge (open-source companion app for many wearables): <https://codeberg.org/Freeyourgadget/Gadgetbridge>

## References

1. Dinh-Le C, Chuang R, Chokshi S, Mann D. Wearable Health Technology and
   Electronic Health Record Integration: Scoping Review and Future Directions.
   *JMIR mHealth and uHealth*. 2019;7(9):e12861.
   doi:[10.2196/12861](https://doi.org/10.2196/12861). PMID
   [31512582](https://pubmed.ncbi.nlm.nih.gov/31512582/); PMCID
   [PMC6746089](https://pmc.ncbi.nlm.nih.gov/articles/PMC6746089/).
2. Nichols JH, Assad RS, Becker J, Dabla PK, Gammie A, Gouget B, Heydlauf M,
   Homsak E, Korita I, Kotani K, Saatçi E, Stankovic S, Uygun ZO, AbdelWareth L.
   Integrating Patient-Generated Health Data from Mobile Devices into Electronic
   Health Records: Best Practice Recommendations by the IFCC Committee on Mobile
   Health and Bioengineering in Laboratory Medicine (C-MHBLM). *EJIFCC*.
   2024;35(4):324–328. PMID [39810897](https://pubmed.ncbi.nlm.nih.gov/39810897/);
   PMCID [PMC11726333](https://pmc.ncbi.nlm.nih.gov/articles/PMC11726333/).
