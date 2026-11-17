#!/bin/bash
#
# Partition distance (GMD / AGMS) between the 30 runs of every network
# (partition_distance.py). Arguments after the script name are passed on.
#
# Needs in this folder: partition_distance.py, compute_features.py,
# run_benchmarks_cluster.py, and the partition files of the 30-run job
# (folder given with --partitions, default var30_partitions).
#
#   Pilot (10 smallest networks of one source, minutes):
#     sbatch -J pdist-test -t 00:30:00 submit_pdist.sh --source pyg --limit 10 --output pdist_test.csv
#
#   Full run, one job per source, each with its own CSV:
#     for s in snap netzschleuder ogb pyg paths; do
#         sbatch -J pdist-$s submit_pdist.sh --source $s --output pdist_$s.csv
#     done
#
#   A job that hit its time limit: resubmit the same line, it resumes.
#
#   Merge when all jobs have finished:
#     head -1 pdist_snap.csv > pdist_summary.csv
#     for s in snap netzschleuder ogb pyg paths; do tail -n +2 pdist_$s.csv >> pdist_summary.csv; done

#SBATCH -A hpc2n2026-113
#SBATCH -J pdist
#SBATCH --output=RES-%x-%j.out
#SBATCH --error=RES-%x-%j.err
#SBATCH --mail-user=bofa0005@ad.umu.se
#SBATCH --mail-type=FAIL
#SBATCH -N 1
#SBATCH -n 1
#SBATCH -c 1                   # one core is enough
#SBATCH --mem=32G              # the modules x modules table of big partitions
#SBATCH -t 24:00:00

ml purge
ml load GCC/12.3.0 OpenMPI/4.1.5 Python/3.11.3

cd $SLURM_SUBMIT_DIR
source /pfs/proj/nobackup/fs/projnb10/icelab-complex-networks/bogi/env/bin/activate

python -u partition_distance.py "$@"
