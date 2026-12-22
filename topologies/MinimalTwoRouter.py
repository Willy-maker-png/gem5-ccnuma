"""Attach one L1 controller, L2 bank and directory to each router."""

from topologies.BaseTopology import SimpleTopology


class MinimalTwoRouter(SimpleTopology):
    description = "MinimalTwoRouter"

    def makeTopology(self, options, network, IntLink, ExtLink, Router):
        routers = [Router(router_id=i, latency=1) for i in (0, 1)]
        network.routers = routers

        # Controller version selects the router.
        if len(self.nodes) != 6:
            raise ValueError("Expected two L1s, two L2 banks and two directories")
        external = []
        for i, controller in enumerate(self.nodes):
            router = routers[int(controller.version)]
            external.append(ExtLink(link_id=i, ext_node=controller,
                                    int_node=router, latency=1))
        network.ext_links = external

        # Garnet needs one link per direction.
        delay = options.inter_node_latency
        network.int_links = [
            IntLink(link_id=6, src_node=routers[0], dst_node=routers[1],
                    src_outport="East", dst_inport="West", latency=delay, weight=1),
            IntLink(link_id=7, src_node=routers[1], dst_node=routers[0],
                    src_outport="West", dst_inport="East", latency=delay, weight=1),
        ]

    def registerTopology(self, options):
        pass  # SE mode needs no OS topology registration.
