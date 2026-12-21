# Check the workflow structure on every run, including the PR introducing a change.
# A skipped job can satisfy a required check, so metadata edits must use the same jobs.
require "yaml"

workflow = YAML.safe_load(File.read(File.expand_path("../workflows/pr-checks.yml", __dir__)))
trigger = workflow.fetch("on")
unless trigger == {"pull_request" => {
  "branches" => %w[develop main], "types" => %w[opened synchronize reopened edited]
}}
  abort "Run the complete PR workflow on edits, retargets and new revisions"
end
unless workflow.fetch("concurrency") == {
  "group" => 'daypick-pr-${{ github.event.pull_request.number }}', "cancel-in-progress" => true
}
  abort "All runs for one PR must share a cancellation group"
end

jobs = workflow.fetch("jobs")
scan = jobs.fetch("scan")
abort "The scan must run on every PR event" if scan.key?("if") || scan.key?("needs")
%w[macos compatibility windows].each do |id|
  job = jobs.fetch(id)
  first = job.fetch("steps").first
  unless job["needs"] == "scan" && job["if"] == '${{ !cancelled() }}' &&
         first["if"] == "needs.scan.result != 'success'" && first["run"] == "exit 1" &&
         !first["continue-on-error"]
    abort "#{id} must fail before checkout when the scan did not succeed"
  end
end
jobs.each do |id, job|
  if job["continue-on-error"] || job.fetch("steps").any? { |step| step["continue-on-error"] }
    abort "#{id} must propagate failures"
  end
end
puts "PASS PR triggers, concurrency and failure propagation"
