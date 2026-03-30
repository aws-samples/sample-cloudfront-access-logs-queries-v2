from aws_cdk import (
    Duration,
    Stack,
    CfnParameter,
    Fn,
    aws_athena as athena,
    aws_cloudwatch as cloudwatch,
    aws_ec2 as ec2,
    aws_lambda as _lambda,
    aws_logs as logs,
    aws_cloudfront as cloudfront,
    aws_events as events,
    aws_events_targets as targets,
    aws_glue as glue,
    aws_iam as iam,
    aws_s3 as s3,
    aws_s3_deployment as s3_deployment,
    aws_sqs as sqs,
    RemovalPolicy,
    CfnOutput,
)
from constructs import Construct
from cdk_nag import NagSuppressions

GLUE_TABLE = "cloudfront_access_logs"


class CfAccessLogsQueriesV2Stack(Stack):
    def __init__(self, scope: Construct, construct_id: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)

        # Stack parameters for lifecycle management
        ia_transition_days = CfnParameter(
            self,
            "IATransitionDays",
            type="Number",
            default=30,
            description="Number of days before transitioning logs to Infrequent Access",
            min_value=30,
            max_value=365)

        retention_days = CfnParameter(
            self,
            "LogRetentionDays",
            type="Number",
            default=90,
            description="Number of days to retain CloudFront logs before deletion",
            min_value=31,
            max_value=3650)

        additional_distribution_ids = CfnParameter(
            self, "AdditionalDistributionIds",
            type="CommaDelimitedList",
            default="",
            description="Optional comma-separated list of additional CloudFront distribution IDs to include in partitioning (leave empty for single distribution)"
        )

        athena_results_retention_days = CfnParameter(
            self,
            "AthenaResultsRetentionDays",
            type="Number",
            default=7,
            description="Number of days to retain Athena query results before automatic deletion",
            min_value=1,
            max_value=365)

        enable_vpc_flow_logs = CfnParameter(
            self, "EnableVPCFlowLogs",
            type="String",
            default="false",
            allowed_values=["true", "false"],
            description="Enable VPC Flow Logs for network traffic analysis (default: false)"
        )

        self._apply_common_tags()

        vpc = ec2.Vpc(
            self, "LambdaVpc",
            max_azs=2,
            nat_gateways=0,
            subnet_configuration=[
                ec2.SubnetConfiguration(
                    name="Private",
                    subnet_type=ec2.SubnetType.PRIVATE_ISOLATED,
                    cidr_mask=24
                )
            ],
            enable_dns_hostnames=True,
            enable_dns_support=True
        )

        # Conditionally create VPC Flow Logs
        if enable_vpc_flow_logs.value_as_string == "true":
            flow_logs_bucket = s3.Bucket(
                self, "VPCFlowLogsBucket",
                removal_policy=RemovalPolicy.DESTROY,
                encryption=s3.BucketEncryption.S3_MANAGED,
                block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
                auto_delete_objects=True,
                versioned=True,
                enforce_ssl=True,
                lifecycle_rules=[
                    s3.LifecycleRule(
                        id="VPCFlowLogsLifecycle",
                        enabled=True,
                        transitions=[
                            s3.Transition(
                                storage_class=s3.StorageClass.INFREQUENT_ACCESS,
                                transition_after=Duration.days(30)
                            )
                        ],
                        expiration=Duration.days(90)
                    )
                ]
            )

            flow_log_role = iam.Role(
                self, "VPCFlowLogRole",
                assumed_by=iam.ServicePrincipal("vpc-flow-logs.amazonaws.com"),
                description="Role for VPC Flow Logs to write to S3"
            )

            flow_logs_bucket.grant_write(flow_log_role)

            vpc_flow_log = ec2.CfnFlowLog(
                self, "VPCFlowLog",
                resource_type="VPC",
                resource_ids=[vpc.vpc_id],
                traffic_type="ALL",
                log_destination_type="s3",
                log_destination=flow_logs_bucket.bucket_arn,
                log_format="${version} ${account-id} ${interface-id} ${srcaddr} ${dstaddr} ${srcport} ${dstport} ${protocol} ${packets} ${bytes} ${start} ${end} ${action} ${log-status}",
                max_aggregation_interval=60
            )

            NagSuppressions.add_resource_suppressions(
                flow_logs_bucket,
                [
                    {
                        "id": "AwsSolutions-S1",
                        "reason": "Flow Logs bucket is a secondary logging destination; adding access logging would add cost with minimal security benefit for this sample"
                    }
                ]
            )

            CfnOutput(
                self, "VPCFlowLogsBucketName",
                value=flow_logs_bucket.bucket_name,
                description="S3 bucket for VPC Flow Logs"
            )

            # Suppress VPC Flow Logs nag error since we've enabled it
            NagSuppressions.add_resource_suppressions(
                vpc,
                [
                    {
                        "id": "AwsSolutions-VPC7",
                        "reason": "VPC Flow Logs are enabled via optional parameter"
                    }
                ]
            )
        else:
            # Suppress VPC Flow Logs nag error when disabled by user choice
            NagSuppressions.add_resource_suppressions(
                vpc,
                [
                    {
                        "id": "AwsSolutions-VPC7",
                        "reason": "VPC Flow Logs are optional and disabled by default. Enable via EnableVPCFlowLogs parameter."
                    }
                ]
            )

        s3_endpoint = vpc.add_gateway_endpoint(
            "S3Endpoint", service=ec2.GatewayVpcEndpointAwsService.S3, subnets=[
                ec2.SubnetSelection(
                    subnet_type=ec2.SubnetType.PRIVATE_ISOLATED)])

        glue_endpoint = vpc.add_interface_endpoint(
            "GlueEndpoint",
            service=ec2.InterfaceVpcEndpointAwsService.GLUE,
            subnets=ec2.SubnetSelection(
                subnet_type=ec2.SubnetType.PRIVATE_ISOLATED))

        athena_endpoint = vpc.add_interface_endpoint(
            "AthenaEndpoint",
            service=ec2.InterfaceVpcEndpointAwsService.ATHENA,
            subnets=ec2.SubnetSelection(
                subnet_type=ec2.SubnetType.PRIVATE_ISOLATED))

        # Suppress CDK Nag validation failures for VPC endpoint security groups
        # These warnings occur because the VPC CIDR is resolved via CloudFormation intrinsic function
        # at deployment time, not during CDK synthesis, so the rule cannot validate the actual value
        NagSuppressions.add_resource_suppressions(
            glue_endpoint,
            [
                {
                    "id": "CdkNagValidationFailure",
                    "reason": "VPC CIDR block is resolved at deployment time via Fn::GetAtt. Security group correctly restricts ingress to VPC CIDR only."
                }
            ],
            apply_to_children=True
        )

        NagSuppressions.add_resource_suppressions(
            athena_endpoint,
            [
                {
                    "id": "CdkNagValidationFailure",
                    "reason": "VPC CIDR block is resolved at deployment time via Fn::GetAtt. Security group correctly restricts ingress to VPC CIDR only."
                }
            ],
            apply_to_children=True
        )

        lambda_security_group = ec2.SecurityGroup(
            self, "LambdaSecurityGroup",
            vpc=vpc,
            description="Security group for partition manager Lambda",
            allow_all_outbound=False
        )

        lambda_security_group.add_egress_rule(
            peer=ec2.Peer.ipv4(vpc.vpc_cidr_block),
            connection=ec2.Port.tcp(443),
            description="HTTPS to VPC endpoints"
        )

        logging_bucket = s3.Bucket(
            self, "LoggingBucket",
            removal_policy=RemovalPolicy.DESTROY,
            encryption=s3.BucketEncryption.S3_MANAGED,
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            auto_delete_objects=True,
            versioned=True,
            object_ownership=s3.ObjectOwnership.OBJECT_WRITER,
            enforce_ssl=True,
            lifecycle_rules=[
                s3.LifecycleRule(
                    id="CloudFrontLogsLifecycle",
                    enabled=True,
                    transitions=[
                        s3.Transition(
                            storage_class=s3.StorageClass.INFREQUENT_ACCESS,
                            transition_after=Duration.days(
                                ia_transition_days.value_as_number)
                        )
                    ],
                    expiration=Duration.days(retention_days.value_as_number),
                    abort_incomplete_multipart_upload_after=Duration.days(7)
                ),
                s3.LifecycleRule(
                    id="AthenaResultsLifecycle",
                    enabled=True,
                    prefix="athena-results/",
                    expiration=Duration.days(athena_results_retention_days.value_as_number)
                ),
                s3.LifecycleRule(
                    id="AthenaQueryResultsLifecycle",
                    enabled=True,
                    prefix="athena_query_results/",
                    expiration=Duration.days(athena_results_retention_days.value_as_number)
                )
            ]
        )

        main_bucket = s3.Bucket(
            self, "MainBucket",
            removal_policy=RemovalPolicy.DESTROY,
            encryption=s3.BucketEncryption.S3_MANAGED,
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            enforce_ssl=True,
            auto_delete_objects=True
        )

        # Suppress S3 access logging for demo buckets
        NagSuppressions.add_resource_suppressions(
            logging_bucket,
            [
                {
                    "id": "AwsSolutions-S1",
                    "reason": "Logging bucket is the log destination itself; adding another layer of access logging adds cost without meaningful benefit for this sample"
                }
            ]
        )

        NagSuppressions.add_resource_suppressions(
            main_bucket,
            [
                {
                    "id": "AwsSolutions-S1",
                    "reason": "Server access logging unnecessary for demo website bucket"
                }
            ]
        )

        s3_deploy = s3_deployment.BucketDeployment(
            self, "DeployWebsite",
            sources=[s3_deployment.Source.asset("website")],
            destination_bucket=main_bucket,
            use_efs=False,
            memory_limit=512
        )

        # Suppress CDK Nag warnings for BucketDeployment Lambda (managed by CDK)
        NagSuppressions.add_resource_suppressions_by_path(
            self,
            f"/{self.node.path}/Custom::CDKBucketDeployment8693BB64968944B69AAFB0CC9EB8756C512MiB",
            [
                {
                    "id": "AwsSolutions-L1",
                    "reason": "BucketDeployment Lambda is managed by CDK and will be updated when CDK updates the construct"
                },
                {
                    "id": "AwsSolutions-IAM4",
                    "reason": "BucketDeployment Lambda is managed by CDK construct and uses AWS managed policy. Custom policy not feasible for CDK-managed resources.",
                    "appliesTo": [
                        "Policy::arn:<AWS::Partition>:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
                    ]
                },
                {
                    "id": "AwsSolutions-IAM5",
                    "reason": "S3 wildcard actions generated by CDK BucketDeployment construct for asset deployment. Not user-configurable.",
                    "appliesTo": [
                        "Action::s3:GetBucket*",
                        "Action::s3:GetObject*",
                        "Action::s3:List*",
                        "Action::s3:Abort*",
                        "Action::s3:DeleteObject*",
                        "Resource::arn:<AWS::Partition>:s3:::cdk-hnb659fds-assets-<AWS::AccountId>-<AWS::Region>/*",
                        "Resource::<MainBucket25325F05.Arn>/*"
                    ]
                }
            ],
            apply_to_children=True
        )

        main_bucket.add_to_resource_policy(
            iam.PolicyStatement(
                effect=iam.Effect.DENY,
                actions=["s3:GetObject"],
                principals=[iam.AnyPrincipal()],
                resources=[main_bucket.arn_for_objects("*")],
                conditions={
                    "StringNotEquals": {
                        "aws:PrincipalServiceName": "cloudfront.amazonaws.com"
                    }
                }
            )
        )

        logging_bucket.add_to_resource_policy(
            iam.PolicyStatement(
                sid="AllowCloudFrontLogDelivery",
                actions=["s3:PutObject"],
                principals=[iam.ServicePrincipal("delivery.logs.amazonaws.com")],
                resources=[f"{logging_bucket.bucket_arn}/*"],
                conditions={
                    "StringEquals": {
                        "aws:SourceAccount": self.account
                    }
                }
            )
        )

        logging_bucket.add_to_resource_policy(
            iam.PolicyStatement(
                sid="AllowCloudFrontLogDeliveryAcl",
                actions=["s3:GetBucketAcl"],
                principals=[iam.ServicePrincipal("delivery.logs.amazonaws.com")],
                resources=[logging_bucket.bucket_arn],
                conditions={
                    "StringEquals": {
                        "aws:SourceAccount": self.account
                    }
                }
            )
        )

        logging_bucket.add_to_resource_policy(
            iam.PolicyStatement(
                sid="DenyInsecureTransport",
                effect=iam.Effect.DENY,
                principals=[iam.AnyPrincipal()],
                actions=["s3:*"],
                resources=[
                    logging_bucket.bucket_arn,
                    f"{logging_bucket.bucket_arn}/*"
                ],
                conditions={
                    "Bool": {
                        "aws:SecureTransport": "false"
                    }
                }
            )
        )

        cloudfront_oac = cloudfront.CfnOriginAccessControl(
            self,
            "CloudFrontOAC",
            origin_access_control_config=cloudfront.CfnOriginAccessControl.OriginAccessControlConfigProperty(
                name="CloudFrontS3OAC",
                origin_access_control_origin_type="s3",
                signing_behavior="always",
                signing_protocol="sigv4"))

        s3_origin_config = cloudfront.CfnDistribution.OriginProperty(
            domain_name=main_bucket.bucket_regional_domain_name,
            id="S3Origin",
            s3_origin_config=cloudfront.CfnDistribution.S3OriginConfigProperty(
                origin_access_identity=""
            ),
            origin_access_control_id=cloudfront_oac.ref
        )

        distribution = cloudfront.CfnDistribution(
            self, "LoggedDistribution",
            distribution_config=cloudfront.CfnDistribution.DistributionConfigProperty(
                enabled=True,
                default_root_object="index.html",
                origins=[s3_origin_config],
                default_cache_behavior=cloudfront.CfnDistribution.DefaultCacheBehaviorProperty(
                    target_origin_id="S3Origin",
                    viewer_protocol_policy="redirect-to-https",
                    cache_policy_id="658327ea-f89d-4fab-a63d-7e88639e58f6",
                    compress=True
                )
            )
        )

        # Suppress CloudFront warnings for demo distribution
        NagSuppressions.add_resource_suppressions(
            distribution,
            [
                {
                    "id": "AwsSolutions-CFR1",
                    "reason": "Geo restrictions unnecessary for demo distribution"
                },
                {
                    "id": "AwsSolutions-CFR2",
                    "reason": "AWS WAF integration unnecessary for demo distribution"
                },
                {
                    "id": "AwsSolutions-CFR3",
                    "reason": "Access logging for the demo distribution is handled via V2 Standard logging to S3, not via legacy CloudFront access logs"
                },
                {
                    "id": "AwsSolutions-CFR4",
                    "reason": "Demo distribution uses default CloudFront viewer certificate which does not support custom TLS minimum version configuration"
                }
            ]
        )

        main_bucket.add_to_resource_policy(
            iam.PolicyStatement(
                effect=iam.Effect.ALLOW,
                actions=["s3:GetObject"],
                principals=[iam.ServicePrincipal("cloudfront.amazonaws.com")],
                resources=[main_bucket.arn_for_objects("*")],
                conditions={
                    "StringEquals": {
                        "AWS:SourceArn": f"arn:aws:cloudfront::{self.account}:distribution/{distribution.ref}"
                    }
                }
            )
        )

        main_bucket.add_to_resource_policy(
            iam.PolicyStatement(
                sid="DenyInsecureTransport",
                effect=iam.Effect.DENY,
                principals=[iam.AnyPrincipal()],
                actions=["s3:*"],
                resources=[
                    main_bucket.bucket_arn,
                    f"{main_bucket.bucket_arn}/*"
                ],
                conditions={
                    "Bool": {
                        "aws:SecureTransport": "false"
                    }
                }
            )
        )

        distribution_delivery_source = logs.CfnDeliverySource(
            self,
            "DistributionDeliverySource",
            name="distribution-logs-source",
            log_type="ACCESS_LOGS",
            resource_arn=Stack.of(self).format_arn(
                service="cloudfront",
                region="",
                resource="distribution",
                resource_name=distribution.attr_id
            )
        )

        cf_distribution_delivery_destination = logs.CfnDeliveryDestination(
            self,
            "DistributionDeliveryDestination",
            name="distribution-logs-destination",
            destination_resource_arn=logs.LogGroup(
                self,
                "DistributionLogGroup"
            ).log_group_arn,
            output_format="json"
        )

        s3_distribution_delivery_destination = logs.CfnDeliveryDestination(
            self,
            "S3DistributionDeliveryDestination",
            name="s3-distribution-logs-destination",
            destination_resource_arn=logging_bucket.bucket_arn,
            output_format="parquet"
        )

        s3_delivery = logs.CfnDelivery(
            self,
            "S3DistributionDelivery",
            delivery_source_name=distribution_delivery_source.name,
            delivery_destination_arn=s3_distribution_delivery_destination.attr_arn,
            s3_enable_hive_compatible_path=True,
            s3_suffix_path="{distributionid}/{yyyy}/{MM}/{dd}/{HH}"
        )
        s3_delivery.node.add_dependency(distribution_delivery_source)

        workgroup = athena.CfnWorkGroup(
            self,
            "PartitionManagerWorkgroup",
            name="partition-manager-workgroup",
            description="Workgroup for partition management",
            recursive_delete_option=True,
            state="ENABLED",
            work_group_configuration=athena.CfnWorkGroup.WorkGroupConfigurationProperty(
                enforce_work_group_configuration=True,
                publish_cloud_watch_metrics_enabled=True,
                result_configuration=athena.CfnWorkGroup.ResultConfigurationProperty(
                    output_location=f"s3://{logging_bucket.bucket_name}/athena-results/",
                    encryption_configuration=athena.CfnWorkGroup.EncryptionConfigurationProperty(
                        encryption_option="SSE_S3"
                    )
                ),
                engine_version=athena.CfnWorkGroup.EngineVersionProperty(
                    selected_engine_version="Athena engine version 3"
                )
            )
        )

        glue_database = glue.CfnDatabase(
            self, "CloudFrontLogsDatabase",
            catalog_id=self.account,
            database_input=glue.CfnDatabase.DatabaseInputProperty(
                name="cloudfront_logs_db"
            )
        )

        glue_access_role = iam.Role(
            self,
            "GlueAccessRole",
            assumed_by=iam.ServicePrincipal("glue.amazonaws.com"),
            description="Role for controlled access to CloudFront logs Glue database",
            inline_policies={
                "GlueAccessPolicy": iam.PolicyDocument(
                    statements=[
                        iam.PolicyStatement(
                            sid="AllowGlueAccess",
                            effect=iam.Effect.ALLOW,
                            actions=[
                                "glue:GetDatabase",
                                "glue:GetTable",
                                "glue:GetPartition",
                                "glue:GetPartitions"],
                            resources=[
                                f"arn:aws:glue:{Stack.of(self).region}:{Stack.of(self).account}:database/cloudfront_logs_db",
                                f"arn:aws:glue:{Stack.of(self).region}:{Stack.of(self).account}:table/cloudfront_logs_db/*"])])})

        NagSuppressions.add_resource_suppressions(
            glue_access_role,
            [
                {
                    "id": "AwsSolutions-IAM5",
                    "reason": "Glue table wildcard required for read-only access to all tables in the database, including dynamically created partitions",
                    "appliesTo": ["Resource::arn:aws:glue:<AWS::Region>:<AWS::AccountId>:table/cloudfront_logs_db/*"]
                }
            ]
        )

        glue.CfnTable(
            self, "CloudFrontLogsTable",
            database_name=glue_database.ref,
            catalog_id=self.account,
            table_input=glue.CfnTable.TableInputProperty(
                name="cloudfront_access_logs",
                table_type="EXTERNAL_TABLE",
                parameters={
                    "classification": "parquet",
                    "EXTERNAL": "TRUE"
                },
                partition_keys=[
                    glue.CfnTable.ColumnProperty(
                        name="distribution_id", type="string"),
                    glue.CfnTable.ColumnProperty(name="year", type="string"),
                    glue.CfnTable.ColumnProperty(name="month", type="string"),
                    glue.CfnTable.ColumnProperty(name="day", type="string"),
                    glue.CfnTable.ColumnProperty(name="hour", type="string")
                ],
                storage_descriptor=glue.CfnTable.StorageDescriptorProperty(
                    location=f"s3://{logging_bucket.bucket_name}/AWSLogs/aws-account-id={self.account}/CloudFront/",
                    input_format="org.apache.hadoop.hive.ql.io.parquet.MapredParquetInputFormat",
                    output_format="org.apache.hadoop.hive.ql.io.parquet.MapredParquetOutputFormat",
                    serde_info=glue.CfnTable.SerdeInfoProperty(
                        serialization_library="org.apache.hadoop.hive.ql.io.parquet.serde.ParquetHiveSerDe"
                    ),
                    columns=[
                        glue.CfnTable.ColumnProperty(
                            name="date", type="string"),
                        glue.CfnTable.ColumnProperty(
                            name="time", type="string"),
                        glue.CfnTable.ColumnProperty(
                            name="x_edge_location", type="string"),
                        glue.CfnTable.ColumnProperty(
                            name="sc_bytes", type="string"),
                        glue.CfnTable.ColumnProperty(
                            name="c_ip", type="string"),
                        glue.CfnTable.ColumnProperty(
                            name="cs_method", type="string"),
                        glue.CfnTable.ColumnProperty(
                            name="cs_host", type="string"),
                        glue.CfnTable.ColumnProperty(
                            name="cs_uri_stem", type="string"),
                        glue.CfnTable.ColumnProperty(
                            name="sc_status", type="string"),
                        glue.CfnTable.ColumnProperty(
                            name="cs_referer", type="string"),
                        glue.CfnTable.ColumnProperty(
                            name="cs_user_agent", type="string"),
                        glue.CfnTable.ColumnProperty(
                            name="cs_uri_query", type="string"),
                        glue.CfnTable.ColumnProperty(
                            name="cs_cookie", type="string"),
                        glue.CfnTable.ColumnProperty(
                            name="x_edge_result_type", type="string"),
                        glue.CfnTable.ColumnProperty(
                            name="x_edge_request_id", type="string"),
                        glue.CfnTable.ColumnProperty(
                            name="x_host_header", type="string"),
                        glue.CfnTable.ColumnProperty(
                            name="cs_protocol", type="string"),
                        glue.CfnTable.ColumnProperty(
                            name="cs_bytes", type="string"),
                        glue.CfnTable.ColumnProperty(
                            name="time_taken", type="string"),
                        glue.CfnTable.ColumnProperty(
                            name="x_forwarded_for", type="string"),
                        glue.CfnTable.ColumnProperty(
                            name="ssl_protocol", type="string"),
                        glue.CfnTable.ColumnProperty(
                            name="ssl_cipher", type="string"),
                        glue.CfnTable.ColumnProperty(
                            name="x_edge_response_result_type", type="string"),
                        glue.CfnTable.ColumnProperty(
                            name="cs_protocol_version", type="string"),
                        glue.CfnTable.ColumnProperty(
                            name="fle_status", type="string"),
                        glue.CfnTable.ColumnProperty(
                            name="fle_encrypted_fields", type="string"),
                        glue.CfnTable.ColumnProperty(
                            name="c_port", type="string"),
                        glue.CfnTable.ColumnProperty(
                            name="time_to_first_byte", type="string"),
                        glue.CfnTable.ColumnProperty(
                            name="x_edge_detailed_result_type", type="string"),
                        glue.CfnTable.ColumnProperty(
                            name="sc_content_type", type="string"),
                        glue.CfnTable.ColumnProperty(
                            name="sc_content_len", type="string"),
                        glue.CfnTable.ColumnProperty(
                            name="sc_range_start", type="string"),
                        glue.CfnTable.ColumnProperty(
                            name="sc_range_end", type="string")
                    ]
                )
            )
        )

        partition_dlq = sqs.Queue(
            self, "PartitionManagerDLQ",
            queue_name="partition-manager-dlq",
            encryption=sqs.QueueEncryption.SQS_MANAGED,
            retention_period=Duration.days(14),
            visibility_timeout=Duration.minutes(5),
            enforce_ssl=True
        )

        # Add queue policy to enforce SSL for SQS
        partition_dlq.add_to_resource_policy(
            iam.PolicyStatement(
                sid="DenyInsecureTransport",
                effect=iam.Effect.DENY,
                principals=[iam.AnyPrincipal()],
                actions=["sqs:*"],
                resources=[partition_dlq.queue_arn],
                conditions={
                    "Bool": {
                        "aws:SecureTransport": "false"
                    }
                }
            )
        )

        # Explicit log group for RegisterPartitionLambda so CDK manages its lifecycle
        # and we avoid name-truncation mismatches with IAM policies
        reg_partition_log_group = logs.LogGroup(
            self, "RegisterPartitionLogGroup",
            retention=logs.RetentionDays.ONE_MONTH,
            removal_policy=RemovalPolicy.DESTROY
        )

        # Create custom execution role for RegisterPartitionLambda with scoped permissions
        reg_partition_lambda_role = iam.Role(
            self, "RegisterPartitionLambdaRole",
            assumed_by=iam.ServicePrincipal("lambda.amazonaws.com"),
            description="Custom execution role for RegisterPartitionLambda with least privilege permissions",
            inline_policies={
                "CloudWatchLogsPolicy": iam.PolicyDocument(
                    statements=[
                        iam.PolicyStatement(
                            sid="CreateLogStreamAndPutLogEvents",
                            effect=iam.Effect.ALLOW,
                            actions=[
                                "logs:CreateLogStream",
                                "logs:PutLogEvents"
                            ],
                            resources=[
                                reg_partition_log_group.log_group_arn,
                                f"{reg_partition_log_group.log_group_arn}:*"
                            ]
                        )
                    ]
                ),
                "VPCAccessPolicy": iam.PolicyDocument(
                    statements=[
                        iam.PolicyStatement(
                            sid="VPCNetworkInterfaces",
                            effect=iam.Effect.ALLOW,
                            actions=[
                                "ec2:CreateNetworkInterface",
                                "ec2:DescribeNetworkInterfaces",
                                "ec2:DeleteNetworkInterface",
                                "ec2:AssignPrivateIpAddresses",
                                "ec2:UnassignPrivateIpAddresses"
                            ],
                            resources=["*"]  # EC2 network interface actions don't support resource-level permissions
                        )
                    ]
                ),
                "SQSPolicy": iam.PolicyDocument(
                    statements=[
                        iam.PolicyStatement(
                            sid="SendMessageToDLQ",
                            effect=iam.Effect.ALLOW,
                            actions=["sqs:SendMessage"],
                            resources=[partition_dlq.queue_arn]
                        )
                    ]
                )
            }
        )

        # Suppress the wildcard for EC2 network interface actions (required by AWS)
        NagSuppressions.add_resource_suppressions(
            reg_partition_lambda_role,
            [
                {
                    "id": "AwsSolutions-IAM5",
                    "reason": "EC2 network interface actions (CreateNetworkInterface, DescribeNetworkInterfaces, etc.) do not support resource-level permissions and require wildcard",
                    "appliesTo": ["Resource::*"]
                },
                {
                    "id": "AwsSolutions-IAM5",
                    "reason": "CloudWatch Logs :* suffix targets log streams within the specific CDK-managed log group; not an open wildcard",
                    "appliesTo": ["Resource::<RegisterPartitionLogGroupBF624624.Arn>:*"]
                }
            ]
        )

        # S3 DefaultPolicy suppression moved below after grant_read_write creates the DefaultPolicy

        reg_partition_lambda = _lambda.Function(
            self, "RegisterPartitionLambda",
            runtime=_lambda.Runtime.PYTHON_3_13,
            handler="register_partition.handler",
            code=_lambda.Code.from_asset("functions"),
            architecture=_lambda.Architecture.ARM_64,
            timeout=Duration.minutes(1),
            role=reg_partition_lambda_role,
            log_group=reg_partition_log_group,
            vpc=vpc,
            vpc_subnets=ec2.SubnetSelection(
                subnet_type=ec2.SubnetType.PRIVATE_ISOLATED),
            security_groups=[lambda_security_group],
            dead_letter_queue=partition_dlq,
            retry_attempts=2,
            layers=[
                _lambda.LayerVersion.from_layer_version_arn(
                    self,
                    "PowertoolsLayer",
                    self._get_powertools_layer_arn()
                )
            ],
            environment={
                "ATHENA_QUERY_RESULTS_LOCATION": f"s3://{logging_bucket.bucket_name}/athena_query_results/",
                "ATHENA_WORKGROUP": workgroup.name,
                "GLUE_DATABASE": glue_database.ref,
                "GLUE_TABLE": GLUE_TABLE,
                "LOG_RETENTION_DAYS": retention_days.value_as_string,
                "PRIMARY_DISTRIBUTION_ID": distribution.ref,
                "ADDITIONAL_DISTRIBUTION_IDS": Fn.join(",", additional_distribution_ids.value_as_list),
                "POWERTOOLS_SERVICE_NAME": "PartitionManager",
                "POWERTOOLS_METRICS_NAMESPACE": "PartitionManager"
            }
        )

        logging_bucket.grant_read_write(reg_partition_lambda)

        NagSuppressions.add_resource_suppressions(
            reg_partition_lambda,
            [
                {
                    "id": "AwsSolutions-L1",
                    "reason": "Python 3.13 is the latest runtime with a published AWS Lambda Powertools managed layer.  Will upgrade to 3.14 when the layer becomes available."
                }
            ]
        )

        reg_partition_lambda.add_to_role_policy(
            iam.PolicyStatement(
                actions=[
                    "glue:GetTable",
                    "glue:GetPartition",
                    "glue:GetPartitions",
                    "glue:GetDatabase",
                    "glue:CreatePartition",
                    "glue:BatchCreatePartition",
                    "glue:DeletePartition",
                    "glue:BatchDeletePartition"],
                resources=[
                    f"arn:aws:glue:{Stack.of(self).region}:{Stack.of(self).account}:catalog",
                    f"arn:aws:glue:{Stack.of(self).region}:{Stack.of(self).account}:database/{glue_database.ref}",
                    f"arn:aws:glue:{Stack.of(self).region}:{Stack.of(self).account}:table/{glue_database.ref}/{GLUE_TABLE}"]))

        reg_partition_lambda.add_to_role_policy(
            iam.PolicyStatement(
                actions=[
                    "athena:StartQueryExecution",
                    "athena:GetQueryExecution",
                    "athena:GetWorkGroup"
                ],
                resources=[
                    f"arn:aws:athena:{Stack.of(self).region}:{Stack.of(self).account}:workgroup/{workgroup.name}"
                ]
            )
        )

        # Suppress wildcards in DefaultPolicy (must be after grant_read_write/add_to_role_policy create it)
        NagSuppressions.add_resource_suppressions_by_path(
            self,
            f"/{self.node.path}/RegisterPartitionLambdaRole/DefaultPolicy/Resource",
            [
                {
                    "id": "AwsSolutions-IAM5",
                    "reason": "S3 wildcard actions generated by CDK grant_read_write() helper for bucket access. Actions like Abort* and DeleteObject* support multipart upload cleanup and object lifecycle management.",
                    "appliesTo": [
                        "Action::s3:GetBucket*",
                        "Action::s3:GetObject*",
                        "Action::s3:List*",
                        "Action::s3:Abort*",
                        "Action::s3:DeleteObject*",
                        "Resource::<LoggingBucket1E5A6F3B.Arn>/*"
                    ]
                }
            ]
        )

        scheduler_rule = events.Rule(
            self, "SchedulerRule",
            schedule=events.Schedule.rate(Duration.hours(1))
        )

        scheduler_rule.add_target(targets.LambdaFunction(reg_partition_lambda))

        lambda_error_alarm = cloudwatch.Alarm(
            self, "LambdaErrorAlarm",
            alarm_name="partition-manager-errors",
            alarm_description="Alarm for Lambda function errors",
            metric=reg_partition_lambda.metric_errors(
                period=Duration.minutes(5),
                statistic="Sum"
            ),
            threshold=1,
            evaluation_periods=1,
            comparison_operator=cloudwatch.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD
        )

        lambda_duration_alarm = cloudwatch.Alarm(
            self, "LambdaDurationAlarm",
            alarm_name="partition-manager-duration",
            alarm_description="Alarm for Lambda function high duration",
            metric=reg_partition_lambda.metric_duration(
                period=Duration.minutes(5),
                statistic="Average"
            ),
            threshold=45000,
            evaluation_periods=2,
            comparison_operator=cloudwatch.ComparisonOperator.GREATER_THAN_THRESHOLD
        )

        dlq_message_alarm = cloudwatch.Alarm(
            self, "DLQMessageAlarm",
            alarm_name="partition-manager-dlq-messages",
            alarm_description="Alarm for messages in dead letter queue",
            metric=partition_dlq.metric_approximate_number_of_messages_visible(
                period=Duration.minutes(5),
                statistic="Maximum"
            ),
            threshold=1,
            evaluation_periods=1,
            comparison_operator=cloudwatch.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD
        )

        dashboard = cloudwatch.Dashboard(
            self, "CloudFrontLogsDashboard",
            dashboard_name="CloudFront-Logs-Monitoring"
        )

        dashboard.add_widgets(
            cloudwatch.GraphWidget(
                title="Lambda Function Metrics",
                left=[
                    reg_partition_lambda.metric_invocations(
                        label="Invocations"),
                    reg_partition_lambda.metric_errors(
                        label="Errors"),
                    reg_partition_lambda.metric_duration(
                        label="Duration")],
                width=12,
                height=6),
            cloudwatch.SingleValueWidget(
                title="Dead Letter Queue Messages",
                metrics=[
                    partition_dlq.metric_approximate_number_of_messages_visible(
                        label="DLQ Messages")],
                width=6,
                height=3),
            cloudwatch.SingleValueWidget(
                title="S3 Bucket Objects",
                metrics=[
                    cloudwatch.Metric(
                        namespace="AWS/S3",
                        metric_name="NumberOfObjects",
                        dimensions_map={
                            "BucketName": logging_bucket.bucket_name,
                            "StorageType": "AllStorageTypes"},
                        statistic="Average",
                        label="Total Objects")],
                width=6,
                height=3))

        # Explicit log group for CreateViewLambda so CDK manages its lifecycle
        create_view_log_group = logs.LogGroup(
            self, "CreateViewLogGroup",
            retention=logs.RetentionDays.ONE_MONTH,
            removal_policy=RemovalPolicy.DESTROY
        )

        # Create custom execution role for CreateViewLambda with scoped permissions
        create_view_lambda_role = iam.Role(
            self, "CreateViewLambdaRole",
            assumed_by=iam.ServicePrincipal("lambda.amazonaws.com"),
            description="Custom execution role for CreateViewLambda with least privilege permissions",
            inline_policies={
                "CloudWatchLogsPolicy": iam.PolicyDocument(
                    statements=[
                        iam.PolicyStatement(
                            sid="CreateLogStreamAndPutLogEvents",
                            effect=iam.Effect.ALLOW,
                            actions=[
                                "logs:CreateLogStream",
                                "logs:PutLogEvents"
                            ],
                            resources=[
                                create_view_log_group.log_group_arn,
                                f"{create_view_log_group.log_group_arn}:*"
                            ]
                        )
                    ]
                )
            }
        )

        NagSuppressions.add_resource_suppressions(
            create_view_lambda_role,
            [
                {
                    "id": "AwsSolutions-IAM5",
                    "reason": "CloudWatch Logs :* suffix targets log streams within the specific CDK-managed log group; not an open wildcard",
                    "appliesTo": ["Resource::<CreateViewLogGroupC17C9F83.Arn>:*"]
                }
            ]
        )

        create_view_lambda = _lambda.Function(
            self, "CreateViewLambda",
            runtime=_lambda.Runtime.PYTHON_3_13,
            handler="create_view.handler",
            code=_lambda.Code.from_asset("functions"),
            role=create_view_lambda_role,
            log_group=create_view_log_group,
            timeout=Duration.minutes(5),
            environment={
                "POWERTOOLS_SERVICE_NAME": "ViewCreator"
            }
        )

        NagSuppressions.add_resource_suppressions(
            create_view_lambda,
            [
                {
                    "id": "AwsSolutions-L1",
                    "reason": "Python 3.13 is the latest runtime with a published AWS Lambda Powertools managed layer.  Will upgrade to 3.14 when the layer becomes available."
                }
            ]
        )

        create_view_lambda.add_to_role_policy(
            iam.PolicyStatement(
                actions=[
                    "athena:StartQueryExecution",
                    "athena:GetQueryExecution",
                    "athena:GetQueryResults"],
                resources=[
                    f"arn:aws:athena:{Stack.of(self).region}:{Stack.of(self).account}:workgroup/{workgroup.name}"]))

        create_view_lambda.add_to_role_policy(
            iam.PolicyStatement(
                actions=[
                    "s3:GetBucketLocation",
                    "s3:GetObject",
                    "s3:ListBucket",
                    "s3:PutObject"
                ],
                resources=[
                    logging_bucket.bucket_arn,
                    f"{logging_bucket.bucket_arn}/*"
                ]
            )
        )

        create_view_lambda.add_to_role_policy(
            iam.PolicyStatement(
                actions=[
                    "glue:GetDatabase",
                    "glue:GetDatabases",
                    "glue:GetTable",
                    "glue:CreateTable",
                    "glue:UpdateTable"
                ],
                resources=[
                    f"arn:aws:glue:{Stack.of(self).region}:{Stack.of(self).account}:catalog",
                    f"arn:aws:glue:{Stack.of(self).region}:{Stack.of(self).account}:database/{glue_database.ref}",
                    f"arn:aws:glue:{Stack.of(self).region}:{Stack.of(self).account}:table/{glue_database.ref}/*"
                ]
            )
        )

        # Suppress wildcards in the DefaultPolicy (must be after add_to_role_policy creates it)
        NagSuppressions.add_resource_suppressions_by_path(
            self,
            f"/{self.node.path}/CreateViewLambdaRole/DefaultPolicy/Resource",
            [
                {
                    "id": "AwsSolutions-IAM5",
                    "reason": "S3 bucket wildcard required for Lambda to access objects in logging bucket for Athena query results",
                    "appliesTo": ["Resource::<LoggingBucket1E5A6F3B.Arn>/*"]
                },
                {
                    "id": "AwsSolutions-IAM5",
                    "reason": "Glue table wildcard required because Athena views are stored as Glue tables, and the view name is determined at runtime",
                    "appliesTo": ["Resource::arn:aws:glue:<AWS::Region>:<AWS::AccountId>:table/<CloudFrontLogsDatabase>/*"]
                }
            ]
        )

        from aws_cdk import CustomResource
        create_view_custom_resource = CustomResource(
            self, "CreateFormattedLogsView",
            service_token=create_view_lambda.function_arn,
            properties={
                "QueryString": """
CREATE OR REPLACE VIEW formatted_logs AS
SELECT
  date_parse(concat(date, ' ', time), '%Y-%m-%d %H:%i:%s') timestamp,
  x_edge_location location,
  CAST(sc_bytes AS bigint) bytes,
  c_ip request_ip,
  cs_method method,
  cs_host host,
  cs_uri_stem uri,
  CAST(NULLIF(sc_status, '-') AS integer) status,
  cs_referer referrer,
  cs_user_agent user_agent,
  cs_uri_query query_string,
  cs_cookie cookie,
  x_edge_result_type result_type,
  x_edge_request_id request_id,
  x_host_header host_header,
  cs_protocol request_protocol,
  CAST(cs_bytes AS bigint) request_bytes,
  CAST(time_taken AS double) time_taken,
  x_forwarded_for xforwarded_for,
  ssl_protocol,
  ssl_cipher,
  x_edge_response_result_type response_result_type,
  cs_protocol_version http_version,
  fle_status,
  CAST(NULLIF(fle_encrypted_fields, '-') AS integer) fle_encrypted_fields,
  CAST(NULLIF(c_port, '-') AS integer) c_port,
  CAST(NULLIF(time_to_first_byte, '-') AS double) time_to_first_byte,
  x_edge_detailed_result_type detailed_result_type,
  sc_content_type content_type,
  CAST(NULLIF(sc_content_len, '-') AS bigint) content_len,
  CAST(NULLIF(sc_range_start, '-') AS bigint) range_start,
  CAST(NULLIF(sc_range_end, '-') AS bigint) range_end,
  year,
  month,
  day,
  hour,
  distribution_id
FROM "cloudfront_logs_db"."cloudfront_access_logs"
                """,
                "WorkGroup": workgroup.name,
                "Database": glue_database.ref,
                "OutputLocation": f"s3://{logging_bucket.bucket_name}/athena-results/"
            }
        )

        create_view_custom_resource.node.add_dependency(glue_database)

        CfnOutput(
            self, "DistributionDomainName",
            value=distribution.attr_domain_name,
            description="CloudFront distribution domain name"
        )

    def _get_powertools_layer_arn(self) -> str:
        """Get the appropriate AWS Lambda Powertools layer ARN for the current region."""
        region = Stack.of(self).region

        # Layer version for AWSLambdaPowertoolsPythonV3-python313-arm64
        # To find the latest version, run:
        # aws lambda list-layer-versions --layer-name AWSLambdaPowertoolsPythonV3-python313-arm64 --region <region> --query 'LayerVersions[0].Version' --output text
        layer_version = self.node.try_get_context("powertools_layer_version") or "7"

        return f"arn:aws:lambda:{region}:017000801446:layer:AWSLambdaPowertoolsPythonV3-python313-arm64:{layer_version}"

    def _apply_common_tags(self) -> None:
        """Apply consistent tags to all resources in this stack for identification."""
        from aws_cdk import Tags

        Tags.of(self).add("Project", "CloudFront-Access-Logs-V2")
