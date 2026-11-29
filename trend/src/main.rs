//! Bear Mode Trend Engine - Wǔxíng (五行) Moore State Machine (`branchB/kuma`)

use serde::{Deserialize, Serialize};
use std::env;
use std::error::Error;
use std::fs;

#[derive(Debug, PartialEq, Clone, Serialize, Deserialize)]
pub enum WuxingState {
    Wuji,
    WoodIngested {
        run_id: String,
        candidates: Vec<StagedCandidate>,
    },
    FireEmbedded {
        run_id: String,
        embedded_batch: Vec<CandidateVector>,
    },
    EarthFiltered {
        run_id: String,
        qualified_batch: Vec<CandidateVector>,
    },
    MetalMutated {
        run_id: String,
        mutated_batch: GuaMutatedBatch,
    },
    WaterPersisted {
        run_id: String,
        processed_count: usize,
    },
    Errata {
        code: String,
        message: String,
    },
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct StagedCandidate {
    pub sample_uid: String,
    pub surf: String,
    pub seed_id: String,
    pub x_myth: String,
    pub y_trns: String,
    pub z_tool: String,
    pub id_ref: String,
    pub title: String,
    pub raw_body: Option<String>,
    pub score: f32,
    pub credit_uri: String,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct CandidateVector {
    pub sample_uid: String,
    pub surf: String,
    pub seed_id: String,
    pub x_myth: String,
    pub y_trns: String,
    pub z_tool: String,
    pub id_ref: String,
    pub vector: Vec<f32>,
    pub magnitude: f32,
    pub credit_uri: String,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct CubeThresholds {
    pub mythos_min_distance: f32,
    pub transport_min_distance: f32,
    pub tooling_min_distance: f32,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct GuaMutatedBatch {
    pub hexagram_code: String,
    pub trend_velocity: f32,
    pub ranked_candidates: Vec<CandidateVector>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SweepReport {
    pub run_id: String,
    pub hexagram_code: String,
    pub trend_velocity: f32,
    pub qualified_count: usize,
    pub ranked_candidates: Vec<CandidateVector>,
}

pub struct BearEngineFSM {
    pub state: WuxingState,
    pub thresholds: CubeThresholds,
    pub last_report: Option<SweepReport>,
}

impl BearEngineFSM {
    pub fn new(thresholds: CubeThresholds) -> Self {
        Self {
            state: WuxingState::Wuji,
            thresholds,
            last_report: None,
        }
    }

    pub fn execute_sweep(
        &mut self,
        run_id: &str,
        candidates: Vec<StagedCandidate>,
    ) -> Result<(), Box<dyn Error>> {
        if !matches!(self.state, WuxingState::Wuji) {
            return Err("Engine must be in Wují (Idle) state to execute sweep".into());
        }
        self.last_report = None;
        self.transition_to_wood(run_id, candidates)?;
        while !matches!(self.state, WuxingState::Wuji) {
            self.step()?;
        }
        Ok(())
    }

    pub fn step(&mut self) -> Result<(), Box<dyn Error>> {
        match self.state.clone() {
            WuxingState::Wuji => {}
            WuxingState::WoodIngested { run_id, candidates } => {
                if candidates.is_empty() {
                    self.state = WuxingState::Wuji;
                } else {
                    let embedded = self.embed_candidates(&candidates);
                    self.state = WuxingState::FireEmbedded {
                        run_id,
                        embedded_batch: embedded,
                    };
                }
            }
            WuxingState::FireEmbedded {
                run_id,
                embedded_batch,
            } => {
                let qualified = self.filter_3d_cube(&embedded_batch);
                if qualified.is_empty() {
                    self.state = WuxingState::Wuji;
                } else {
                    self.state = WuxingState::EarthFiltered {
                        run_id,
                        qualified_batch: qualified,
                    };
                }
            }
            WuxingState::EarthFiltered {
                run_id,
                qualified_batch,
            } => {
                let mutated = self.mutate_hexagram_state(&qualified_batch);
                self.state = WuxingState::MetalMutated {
                    run_id,
                    mutated_batch: mutated,
                };
            }
            WuxingState::MetalMutated {
                run_id,
                mutated_batch,
            } => {
                let count = self.persist_to_storage(&run_id, &mutated_batch);
                self.state = WuxingState::WaterPersisted {
                    run_id,
                    processed_count: count,
                };
            }
            WuxingState::WaterPersisted {
                run_id,
                processed_count,
            } => {
                eprintln!(
                    "[Cycle Complete] Run {}: {} candidates consolidated.",
                    run_id, processed_count
                );
                self.state = WuxingState::Wuji;
            }
            WuxingState::Errata { code, message } => {
                eprintln!("[Errata Log] Code: {}, Message: {}", code, message);
                self.state = WuxingState::Wuji;
            }
        }
        Ok(())
    }

    fn transition_to_wood(
        &mut self,
        run_id: &str,
        candidates: Vec<StagedCandidate>,
    ) -> Result<(), Box<dyn Error>> {
        self.state = WuxingState::WoodIngested {
            run_id: run_id.to_string(),
            candidates,
        };
        Ok(())
    }

    fn embed_candidates(&self, candidates: &[StagedCandidate]) -> Vec<CandidateVector> {
        candidates
            .iter()
            .map(|c| {
                let x_val = if c.x_myth.is_empty() { 0.2 } else { 0.85 };
                let y_val = match c.surf.as_str() {
                    "MA" | "BS" => 0.78,
                    "RSS" => 0.65,
                    _ => 0.35,
                };
                let z_val = (0.3 + (c.score.max(0.0) * 0.15)).min(1.5);
                let vec3 = vec![x_val, y_val, z_val];
                let mag = vec3.iter().map(|v| v * v).sum::<f32>().sqrt();
                CandidateVector {
                    sample_uid: c.sample_uid.clone(),
                    surf: c.surf.clone(),
                    seed_id: c.seed_id.clone(),
                    x_myth: c.x_myth.clone(),
                    y_trns: c.y_trns.clone(),
                    z_tool: c.z_tool.clone(),
                    id_ref: c.id_ref.clone(),
                    vector: vec3,
                    magnitude: mag,
                    credit_uri: c.credit_uri.clone(),
                }
            })
            .collect()
    }

    fn filter_3d_cube(&self, batch: &[CandidateVector]) -> Vec<CandidateVector> {
        let mut out: Vec<CandidateVector> = batch
            .iter()
            .filter(|c| {
                let axis_min = match c.surf.as_str() {
                    "MA" | "BS" => self.thresholds.transport_min_distance,
                    "RSS" => self.thresholds.tooling_min_distance,
                    _ => self.thresholds.mythos_min_distance,
                };
                c.magnitude >= axis_min
            })
            .cloned()
            .collect();
        out.sort_by(|a, b| {
            b.magnitude
                .partial_cmp(&a.magnitude)
                .unwrap_or(std::cmp::Ordering::Equal)
        });
        out
    }

    fn mutate_hexagram_state(&self, batch: &[CandidateVector]) -> GuaMutatedBatch {
        let avg_mag = if batch.is_empty() {
            0.0
        } else {
            batch.iter().map(|c| c.magnitude).sum::<f32>() / (batch.len() as f32)
        };
        let hexagram = if avg_mag >= 1.15 {
            "Gua_01_Qian"
        } else if avg_mag >= 0.85 {
            "Gua_29_Kan"
        } else {
            "Gua_52_Gen"
        };
        GuaMutatedBatch {
            hexagram_code: hexagram.to_string(),
            trend_velocity: avg_mag,
            ranked_candidates: batch.to_vec(),
        }
    }

    fn persist_to_storage(&mut self, run_id: &str, batch: &GuaMutatedBatch) -> usize {
        self.last_report = Some(SweepReport {
            run_id: run_id.to_string(),
            hexagram_code: batch.hexagram_code.clone(),
            trend_velocity: batch.trend_velocity,
            qualified_count: batch.ranked_candidates.len(),
            ranked_candidates: batch.ranked_candidates.clone(),
        });
        batch.ranked_candidates.len()
    }
}

fn main() -> Result<(), Box<dyn Error>> {
    let mut args = env::args().skip(1);
    let mut input_path: Option<String> = None;
    let mut run_id = "kuma_sweep".to_string();

    while let Some(arg) = args.next() {
        match arg.as_str() {
            "--input" => input_path = args.next(),
            "--run-id" => {
                if let Some(val) = args.next() {
                    run_id = val;
                }
            }
            _ => {}
        }
    }

    let candidates: Vec<StagedCandidate> = match input_path {
        Some(path) => {
            let raw = fs::read_to_string(&path)?;
            serde_json::from_str(&raw)?
        }
        None => Vec::new(),
    };

    let thresholds = CubeThresholds {
        mythos_min_distance: 0.4,
        transport_min_distance: 0.4,
        tooling_min_distance: 0.4,
    };
    let mut engine = BearEngineFSM::new(thresholds);
    engine.execute_sweep(&run_id, candidates)?;

    let report = engine.last_report.unwrap_or(SweepReport {
        run_id,
        hexagram_code: "Wuji".to_string(),
        trend_velocity: 0.0,
        qualified_count: 0,
        ranked_candidates: Vec::new(),
    });
    println!("{}", serde_json::to_string_pretty(&report)?);
    Ok(())
}