# Project Aegis ? Final ML evaluation

This report consolidates saved experiments. No model was fitted or tuned during Milestone 8. All classification metrics use anomaly as the positive class.

## Application telemetry ? original evaluation

The synthetic dataset expands versioned application fixtures for Field Supply and the Employee Management Portal. Both applications contribute routine and anomalous telemetry. Feature vectors exclude labels, identifiers and provenance markers. Groups stay within their assigned split. A separate 69-event live companion is unlabeled and excluded from training and evaluation. The test variation uses overlapping evidence and more missing observations.

| Partition | Raw | Retained | Retained classes |
|---|---:|---:|---|
| train | 6014 | 1062 | abnormal traffic 81, authentication anomaly 102, denied access 283, normal 344, suspicious data access 252 |
| validation | 2000 | 669 | abnormal traffic 76, authentication anomaly 84, denied access 144, normal 225, suspicious data access 140 |
| test | 2000 | 1098 | abnormal traffic 132, authentication anomaly 150, denied access 158, normal 486, suspicious data access 172 |

| Detector | Accuracy | Precision | Recall | F1 | FPR | TN / FP / FN / TP | Median / P95 ms |
|---|---:|---:|---:|---:|---:|---|---:|
| logistic regression | 64.9% | 65.7% | 77.8% | 71.2% | 51.2% | 237 / 249 / 136 / 476 | 11.89 / 22.15 |
| random forest | 60.7% | 61.0% | 81.7% | 69.8% | 65.8% | 166 / 320 / 112 / 500 | 26.72 / 46.56 |
| isolation forest | 60.9% | 62.3% | 75.5% | 68.3% | 57.4% | 207 / 279 / 150 / 462 | 13.82 / 30.53 |
| sigma | 68.2% | 78.3% | 59.5% | 67.6% | 20.8% | 385 / 101 / 248 / 364 | 0.09 / 0.29 |

The selected Logistic Regression version is **application-v1-42-04e8d51dc4f1**. Random Forest and Isolation Forest are baselines. Sigma is a rule baseline on the same held-out application records. The Logistic Regression model remains advisory because it produced 249 false positives among 486 normal controls.

## Public network benchmark

CSE-CIC-IDS2018 processed flow CSVs came from the official Canadian Institute for Cybersecurity AWS registry. The experiment drew a fixed bounded sample from three capture days, partitioned by day and deduplicated by retained predictor values. Its six network predictors are evaluated separately from the application schema. [Official CSE-CIC-IDS2018 registry](https://registry.opendata.aws/cse-cic-ids2018/)

| Partition | Capture day |
|---|---|
| train | Wednesday-14-02-2018 |
| validation | Thursday-15-02-2018 |
| test | Friday-16-02-2018 |

| Partition | Raw | Retained | Retained classes |
|---|---:|---:|---|
| train | 2304 | 1538 | FTP-BruteForce 5, SSH-Bruteforce 189, normal 1344 |
| validation | 2304 | 2109 | DoS attacks-GoldenEye 96, normal 2013 |
| test | 2304 | 2021 | DoS attacks-Hulk 955, DoS attacks-SlowHTTPTest 18, normal 1048 |

| Detector | Accuracy | Precision | Recall | F1 | FPR | TN / FP / FN / TP | Median / P95 ms |
|---|---:|---:|---:|---:|---:|---|---:|
| logistic regression | 51.9% | 0.0% | 0.0% | 0.0% | 0.0% | 1048 / 0 / 973 / 0 | 17.16 / 31.14 |
| random forest | 52.7% | 100.0% | 1.8% | 3.6% | 0.0% | 1048 / 0 / 955 / 18 | 26.01 / 40.73 |
| isolation forest | 6.3% | 9.9% | 11.7% | 10.7% | 98.8% | 13 / 1035 / 859 / 114 | 12.92 / 30.50 |

The selected public Logistic Regression classifier missed all 973 held-out anomalies. Validation and test capture days differed from training in anomaly families. The public model remains offline. The public benchmark does not support testing the application Sigma rules or drawing production network performance conclusions.

## Independent application refinement

Seed 717 produced disjoint validation and held-out groups. The experiment excluded 2627 unique predictor vectors from the earlier evaluation. Validation contained 147 samples. The holdout contained 296 samples. Validation selected Random Forest with a 0.555 probability threshold under a 20.0% validation false-positive-rate ceiling.

| Partition | Raw | Retained | Retained classes |
|---|---:|---:|---|
| validation | ? | 147 | abnormal traffic 3, authentication anomaly 9, denied access 43, normal 51, suspicious data access 41 |
| test | ? | 296 | abnormal traffic 22, authentication anomaly 15, denied access 58, normal 102, suspicious data access 99 |

| Detector | Accuracy | Precision | Recall | F1 | FPR | TN / FP / FN / TP | Median / P95 ms |
|---|---:|---:|---:|---:|---:|---|---:|
| baseline | 67.6% | 73.6% | 78.9% | 76.1% | 53.9% | 47 / 55 / 41 / 153 | 6.72 / 11.78 |
| refined | 66.2% | 72.0% | 79.4% | 75.5% | 58.8% | 42 / 60 / 40 / 154 | 23.87 / 45.64 |

On the same independent holdout the refined policy increased recall slightly, reduced F1, and increased the false-positive rate. The original application model therefore remains active only in shadow mode. The independent comparison does not replace the earlier experiment.

## Limitations and reproduction

Synthetic controls and anomaly fixtures are deliberately constrained; measured false-positive rates and latency do not predict production outcomes. App counters are often absent in normal live business telemetry. Class weights, feature deduplication, source distribution changes, and modest test populations affect the estimates. The application, public-network, and refinement reports preserve exact per-class results, class distributions, thresholds and confusion matrices. The ZIP contains locally generated model artifacts only. Load Joblib artifacts only from a trusted submission.

Commands and preprocessing details are in [Milestone 5](../../scripts/ml-evaluation.md) and [Milestone 7](../../scripts/response-lab.md).
